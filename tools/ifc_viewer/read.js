import {IfcAPI,IFCRELCONTAINEDINSPATIALSTRUCTURE,IFCRELAGGREGATES,IFCBUILDINGSTOREY,IFCSLAB,IFCCOLUMN,IFCWINDOW,IFCDOOR,IFCBEAM} from 'web-ifc'
const displayColors = new Map([[IFCSLAB,0x85a4cc],[IFCBEAM,0x98b4d2],[IFCCOLUMN,0x80a1c9],[IFCWINDOW,0x5391cb],[IFCDOOR,0xc49974]])
self.onmessage=async({data})=>{
 const api=new IfcAPI()
 let model=-1
 try{
  const bytes=new Uint8Array(data.file?await data.file.arrayBuffer():data.buf)
  if(!new TextDecoder().decode(bytes.subarray(0,4096)).includes('ISO-10303-21'))throw Error('Выберите текстовый файл .ifc (STEP). Архив IFCZIP нужно распаковать.')
  const wasm=data.wasm||new URL('./web-ifc.wasm',self.location.href).href
  await api.Init(()=>wasm,true)
  self.postMessage({step:'Читаем структуру IFC…'})
  model=api.OpenModel(bytes,{COORDINATE_TO_ORIGIN:true,CIRCLE_SEGMENTS:12})
  if(model<0)throw Error('Не удалось прочитать модель IFC.')
  const parent=new Map(),floors=new Map()
  const line=id=>{try{return api.GetLine(model,id)}catch{return null}}
  function each(type,fn){
   const ids=api.GetLineIDsWithType(model,type)
   for(let i=0;i<ids.size();i++){const obj=line(ids.get(i));if(obj)fn(obj)}
  }
  each(IFCBUILDINGSTOREY,o=>floors.set(o.expressID,{id:o.expressID,label:String(o.Name?.value||o.LongName?.value||'Этаж #'+o.expressID),z:Number(o.Elevation?.value??0)}))
  each(IFCRELAGGREGATES,r=>{for(const x of r.RelatedObjects||[])parent.set(x.value,r.RelatingObject?.value)})
  each(IFCRELCONTAINEDINSPATIALSTRUCTURE,r=>{for(const x of r.RelatedElements||[])parent.set(x.value,r.RelatingStructure?.value)})
  function floorOf(id){
   for(let k=0;k<24&&id;k++){if(floors.has(id))return id;id=parent.get(id)}
   return 0
  }
  const groups=new Map(),seen=new Set()
  let count=0,skips=0,triangles=0
  // Геометрия упакована по этажам. У каждого пакета один вызов отрисовки.
  function flush(key){
   const b=groups.get(key)
   if(!b||!b.i)return
   const pos=b.pos.slice(0,b.v*3),color=b.color.slice(0,b.v*3),idx=b.idx.slice(0,b.i)
   self.postMessage({key,pos,color,idx,pieces:b.pieces},[pos.buffer,color.buffer,idx.buffer])
   groups.delete(key)
  }
  function batch(key,n,m){
   let b=groups.get(key)
   if(b&&(b.v+n>b.pos.length/3||b.i+m>b.idx.length)){flush(key);b=null}
   if(!b){
    const len=Math.max(n,8192)*3
    b={v:0,i:0,pos:new Float32Array(len),color:new Uint8Array(len),idx:new Uint32Array(Math.max(m,32768)),pieces:[]}
    groups.set(key,b)
   }
   return b
  }
  api.StreamAllMeshes(model,mesh=>{
   const id=mesh.expressID,key=floorOf(id)
   const obj=line(id),type=obj?.type??api.GetLineType(model,id)
   const tag=api.GetNameFromTypeCode(type)||'IFC'
   const rgb=displayColors.get(type)||0xd3dfed
   let rendered=false
   for(let j=0;j<mesh.geometries.size();j++){
    let g
    try{
     const ref=mesh.geometries.get(j)
     g=api.GetGeometry(model,ref.geometryExpressID)
     const vs=api.GetVertexArray(g.GetVertexData(),g.GetVertexDataSize())
     const ix=api.GetIndexArray(g.GetIndexData(),g.GetIndexDataSize())
     if(!ix.length||!vs.length)continue
     const n=vs.length/6,t=ref.flatTransformation,c=ref.color
     let r=rgb>>16,green=(rgb>>8)&255,blue=rgb&255
     if(ref.hasColor&&c){r=c.x*255;green=c.y*255;blue=c.z*255}
     const b=batch(key,n,ix.length)
     b.pieces.push({start:b.i,end:b.i+ix.length,id,tag,name:String(obj?.Name?.value||obj?.ObjectType?.value||tag),guid:String(obj?.GlobalId?.value||'')})
     for(let k=0,a=b.v*3;k<vs.length;k+=6,a+=3){
      const x=vs[k],y=vs[k+1],z=vs[k+2]
      b.pos[a]=x*t[0]+y*t[4]+z*t[8]+t[12]
      b.pos[a+1]=x*t[1]+y*t[5]+z*t[9]+t[13]
      b.pos[a+2]=x*t[2]+y*t[6]+z*t[10]+t[14]
      b.color[a]=r;b.color[a+1]=green;b.color[a+2]=blue
     }
     for(let k=0;k<ix.length;k++)b.idx[b.i+k]=ix[k]+b.v
     b.v+=n;b.i+=ix.length;triangles+=ix.length/3
     seen.add(key);rendered=true
    }catch{skips++}finally{g?.delete()}
   }
   if(rendered&&++count%1000===0)self.postMessage({step:'Обработано элементов · '+count})
  })
  for(const key of groups.keys())flush(key)
  if(!count)throw Error('В файле нет доступной 3D-геометрии.')
  const levels=Array.from(floors.values()).filter(f=>seen.has(f.id)).sort((a,b)=>a.z-b.z)
  if(seen.has(0)&&levels.length)levels.push({id:0,label:'Без этажа'})
  self.postMessage({done:true,schema:api.GetModelSchema(model),count,triangles,levels,skips})
 }catch(err){self.postMessage({error:err?.message||'Ошибка чтения IFC.'})}
 finally{if(model>=0)api.CloseModel(model)}
}
