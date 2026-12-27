import * as T from 'three'
import {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js'
const $=id=>document.getElementById(id)
const icons={folder:'M2 6a2 2 0 0 1 2-2h6l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z M2 11h20',box:'M12 2l9 5v10l-9 5-9-5V7z M3 7l9 5 9-5M12 12v10',x:'M6 6l12 12M6 18L18 6',fit:'M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5',moon:'M19 15A8 8 0 0 1 9 4a8.6 8.6 0 1 0 10 11Z',sun:'M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1'}
const icon=k=>'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[k]+'"/></svg>'
document.querySelectorAll('i[data-icon]').forEach(x=>x.outerHTML=icon(x.dataset.icon))
const scene=new T.Scene(),group=new T.Group(),camera=new T.OrthographicCamera(-1,1,1,-1,.01,10000)
const basic=new T.MeshStandardMaterial({side:T.DoubleSide,vertexColors:true,flatShading:true,roughness:.88})
const selected=new T.MeshBasicMaterial({color:0xff9f28,side:T.DoubleSide,polygonOffset:true,polygonOffsetUnits:-2,polygonOffsetFactor:-2})
scene.add(group,new T.HemisphereLight(0xfffcfa,0xb7c9e8,1.85))
const sun=new T.DirectionalLight(0xfffafa,2.1);sun.position.set(6,11,4);scene.add(sun)
let renderer,controls,worker,url,wasm,queued=0,height=1,mode='iso',sel=[],state,seq=0,startTime
let theme=''
try{theme=localStorage.getItem('quantor-ifc.theme')||localStorage.getItem('quantor-theme')||''}catch{}
const sys=matchMedia('(prefers-color-scheme: dark)')
function updateTheme(){
 const dark=theme?theme==='dark':sys.matches
 document.documentElement.style.colorScheme=dark?'dark':'light'
 $('theme').innerHTML=icon(dark?'sun':'moon')
 $('theme').title=dark?'Светлая тема':'Тёмная тема'
}
$('theme').onclick=()=>{theme=document.documentElement.style.colorScheme==='dark'?'light':'dark';try{localStorage.setItem('quantor-ifc.theme',theme)}catch{}updateTheme()}
sys.addEventListener('change',updateTheme);updateTheme()
function request(){
 if(!queued&&renderer)queued=requestAnimationFrame(()=>{queued=0;renderer.render(scene,camera)})
}
function resize(){
 if(!renderer)return
 const {clientWidth:w,clientHeight:h}=$('canvas')
 if(!w||!h)return
 renderer.setSize(w,h,false)
 camera.top=height/2;camera.bottom=-height/2;camera.left=-height*w/h/2;camera.right=-camera.left;camera.updateProjectionMatrix();request()
}
function setup(){
 if(renderer)return
 const canvas=document.createElement('canvas')
 renderer=new T.WebGLRenderer({canvas,antialias:true,alpha:true,powerPreference:'low-power'})
 renderer.setPixelRatio(Math.min(1.75,devicePixelRatio))
 $('canvas').append(canvas)
 controls=new OrbitControls(camera,canvas)
 controls.zoomToCursor=true;controls.screenSpacePanning=true;controls.minZoom=.015;controls.maxZoom=10000
 controls.addEventListener('change',request)
 let portrait=matchMedia('(orientation: portrait)').matches
 new ResizeObserver(()=>{
  const next=matchMedia('(orientation: portrait)').matches
  if(state&&next!==portrait&&matchMedia('(pointer:coarse)').matches)fit()
  else resize()
  portrait=next
 }).observe($('canvas'))
 let start
 canvas.addEventListener('pointerdown',e=>{start=[e.clientX,e.clientY]})
 canvas.addEventListener('pointerup',e=>{if(e.button===0&&start&&Math.hypot(e.clientX-start[0],e.clientY-start[1])<4)pick(e)})
 canvas.addEventListener('dblclick',()=>sel.length?fit(sel):fit())
 resize()
}
function clearSelection(){
 sel.forEach(m=>{scene.remove(m);m.geometry.dispose()});sel=[];$('info').hidden=true;request()
}
function purge(){
 clearSelection()
 for(const m of group.children)m.geometry.dispose()
 group.clear();state=null;$('empty').hidden=false;$('tools').hidden=true;$('stats').textContent='IFC · Только просмотр';$('name').textContent='Просмотр модели'
 request()
}
function fit(items=group.children){
 if(!state)return
 const box=new T.Box3()
 for(const m of items)if(m.visible)box.union(m.geometry.boundingBox)
 if(box.isEmpty())return
 const center=box.getCenter(new T.Vector3()),d=box.getSize(new T.Vector3()),r=Math.max(.001,d.length())
 const plan=mode==='plan',v=plan?new T.Vector3(0,1,.00001):new T.Vector3(.86,.74,1)
 camera.position.copy(center).addScaledVector(v.normalize(),2*r)
 camera.near=r/2000;camera.far=10*r;camera.zoom=1
 camera.lookAt(center);camera.updateMatrixWorld()
 const view=box.clone().applyMatrix4(camera.matrixWorldInverse).getSize(new T.Vector3())
 height=1.28*Math.max(view.y,view.x*$('canvas').clientHeight/Math.max(1,$('canvas').clientWidth),.0001)
 controls.target.copy(center);controls.enableRotate=!plan;controls.mouseButtons.LEFT=plan?T.MOUSE.PAN:T.MOUSE.ROTATE
 controls.touches.ONE=plan?T.TOUCH.PAN:T.TOUCH.ROTATE
 controls.update();resize()
 $('plan').classList.toggle('active',plan);$('iso').classList.toggle('active',!plan)
}
function pick(e){
 if(!state)return
 const rect=renderer.domElement.getBoundingClientRect()
 const ray=new T.Raycaster()
 ray.setFromCamera({x:2*(e.clientX-rect.left)/rect.width-1,y:1-2*(e.clientY-rect.top)/rect.height},camera)
 const hit=ray.intersectObjects(group.children.filter(m=>m.visible),false)[0]
 clearSelection()
 if(!hit)return
 const f=hit.faceIndex*3,info=hit.object.userData.pieces.find(p=>p.start<=f&&p.end>f)
 if(!info)return
 for(const m of group.children){
  if(!m.visible)continue
  for(const p of m.userData.pieces){
   if(p.id!==info.id)continue
   const geo=new T.BufferGeometry(),points=new Float32Array((p.end-p.start)*3)
   const pos=m.geometry.attributes.position.array
   for(let j=p.start;j<p.end;j++){const a=m.geometry.index.array[j]*3;points.set(pos.subarray(a,a+3),(j-p.start)*3)}
   geo.setAttribute('position',new T.BufferAttribute(points,3));geo.computeBoundingBox()
   const highlight=new T.Mesh(geo,selected);sel.push(highlight);scene.add(highlight)
  }
 }
 $('element').textContent=info.name
 const level=state.levels.find(l=>l.id===hit.object.userData.key)
 $('type').textContent=[info.tag,'#'+info.id,level?.label].filter(Boolean).join(' · ')
 $('guid').textContent=info.guid;$('info').hidden=false;request()
}
function levelChanged(){
 if(!state)return
 clearSelection()
 const key=$('level').value
 let ids=new Set()
 for(const m of group.children){
  m.visible=key==='all'||String(m.userData.key)===key
  if(m.visible)for(const p of m.userData.pieces)ids.add(p.id)
 }
 $('stats').textContent=state.schema+' · Элементов '+ids.size.toLocaleString('ru')+(key==='all'?'':' из '+state.count.toLocaleString('ru'))+(state.skips?' · Пропущено фрагментов '+state.skips:'')
 fit()
}
function part(b){
 const geo=new T.BufferGeometry()
 geo.setAttribute('position',new T.BufferAttribute(b.pos,3))
 geo.setAttribute('color',new T.BufferAttribute(b.color,3,true))
 geo.setIndex(new T.BufferAttribute(b.idx,1));geo.computeBoundingBox()
 const mesh=new T.Mesh(geo,basic);mesh.visible=false
 mesh.userData={key:b.key,pieces:b.pieces};group.add(mesh)
}
function message(text,error=false){
 $('message').hidden=false;$('text').textContent=text;$('cancel').textContent=error?'Закрыть':'Отмена'
}
function stop(){
 worker?.terminate();worker=null
 if(url)URL.revokeObjectURL(url)
 if(wasm)URL.revokeObjectURL(wasm)
 url=wasm=null;$('message').hidden=true
}
function fail(err){
 stop();purge();message(String(err).slice(0,200),true)
}
async function unpack(s){
 const raw=atob(s),arr=new Uint8Array(raw.length)
 for(let i=0;i<raw.length;i++)arr[i]=raw.charCodeAt(i)
 return new Uint8Array(await new Response(new Blob([arr]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer())
}
async function load(name,source){
 let partName='WebGL'
 const job=++seq
 stop();purge();startTime=performance.now()
 $('name').textContent=name;$('name').title=name;$('empty').hidden=true;message('Открываем IFC…')
 try{
  setup()
  const file=source instanceof File?source:null
  partName='Чтение файла';const buf=file?null:await source()
  if(seq!==job)return
  if(window.portable){
   partName='Распаковка';const [parser,binary]=await Promise.all([unpack(window.portable.parser),unpack(window.portable.binary)])
   if(job!==seq)return
   url=URL.createObjectURL(new Blob([parser],{type:'text/javascript'}))
   wasm=URL.createObjectURL(new Blob([binary],{type:'application/wasm'}))
  }
  partName='Worker';worker=new Worker(url||'./read.js')
  worker.onerror=e=>fail(e.message||'Ошибка запуска модуля IFC')
  worker.onmessage=({data})=>{
   if(job!==seq)return
   if(data.error)return fail(data.error)
   if(data.step)return message(data.step)
   if(data.pos)return part(data)
   if(data.done){
    stop();state=data;mode='iso'
    $('level').replaceChildren(new Option('Все этажи','all'),...data.levels.map(l=>new Option(l.label,String(l.id))))
    $('level').hidden=!data.levels.length
    $('tools').hidden=false;levelChanged()
    document.title=name+' — Quantor IFC'
    requestAnimationFrame(()=>{if(job===seq)console.info('IFC',data.count,data.triangles,Math.round(performance.now()-startTime))})
   }
  }
  worker.postMessage({buf,file,wasm},file?[]:[buf])
 }catch(e){if(seq===job)fail(partName+' · '+String(e.message||e))}
}
function open(file){if(file)load(file.name,file)}
$('file').onchange=e=>{open(e.target.files[0]);e.target.value=''}
$('pick').onclick=$('open').onclick=()=>window.webkit?.messageHandlers?.choose?window.webkit.messageHandlers.choose.postMessage('open'):$('file').click()
$('example').onclick=()=>load('Bereg-K2-demo.ifc',async()=>window.portable?(await unpack(window.portable.example)).buffer:(await fetch('./Bereg-K2-demo.ifc')).arrayBuffer())
$('cancel').onclick=()=>{seq++;stop();purge()}
$('level').onchange=levelChanged
$('close').onclick=clearSelection
$('plan').onclick=()=>{mode='plan';fit()}
$('iso').onclick=()=>{mode='iso';fit()}
$('fit').onclick=()=>fit()
window.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&sel.length){clearSelection();e.stopImmediatePropagation()}
 if((e.metaKey||e.ctrlKey)&&e.code==='KeyO'){e.preventDefault();$('open').click();return}
 if(e.target.tagName==='SELECT'||e.metaKey||e.ctrlKey)return
 if(e.code==='KeyF')fit()
 if(e.key==='1')$('iso').click()
 if(e.key==='2')$('plan').click()
})
for(const type of ['dragover','dragleave','drop'])window.addEventListener(type,e=>{
 e.preventDefault();$('target').hidden=type!=='dragover'
 if(type==='drop')open(e.dataTransfer.files[0])
})
window.nativeOpen=name=>load(name,async()=>{const r=await fetch('/model?job='+seq);if(!r.ok)throw Error('Не удалось открыть файл на Mac');return r.arrayBuffer()})
window.nativeExample=()=>$('example').click()
if(window.parent!==window && /^https?:/.test(window.origin)){
 window.addEventListener('message',e=>{
  if(e.origin!==window.origin||e.source!==window.parent||e.data?.type!=='quantor:model'||!(e.data.blob instanceof Blob))return
  open(new File([e.data.blob],'Quantor.ifc'))
 })
 window.addEventListener('keydown',e=>{if(e.key==='Escape')window.parent.postMessage('quantor:close',window.origin)})
}
