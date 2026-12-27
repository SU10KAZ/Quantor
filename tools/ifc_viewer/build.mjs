import {gzipSync} from 'node:zlib'
import {build} from 'esbuild'
import {mkdirSync,writeFileSync,readFileSync,copyFileSync} from 'node:fs'
const read=f=>readFileSync(f,'utf8')
mkdirSync('site',{recursive:true})
for(const name of ['read','viewer']){
 await build({entryPoints:[name+'.js'],outfile:'site/'+name+'.js',bundle:true,format:'iife',platform:'browser',minify:true,target:'es2022',legalComments:'inline',define:{'import.meta.url':'self.location.href'}})
}
for(const f of ['index.html','Bereg-K2-demo.ifc','viewer.css'])copyFileSync(f,'site/'+f)
copyFileSync('node_modules/web-ifc/web-ifc.wasm','site/web-ifc.wasm')
const license='web-ifc 0.0.81 · Source: https://github.com/ThatOpen/engine_web-ifc/tree/0.0.81 '+String.fromCharCode(10)+read('node_modules/web-ifc/LICENSE.md')+String.fromCharCode(10)+read('node_modules/three/LICENSE')
writeFileSync('site/NOTICE.txt',license)
const b64=f=>gzipSync(readFileSync('site/'+f),{level:9}).toString('base64')
const src='window.portable='+JSON.stringify({parser:b64('read.js'),binary:b64('web-ifc.wasm'),example:b64('Bereg-K2-demo.ifc')})+';'+read('site/viewer.js')
const single=read('index.html').replace('<link rel="stylesheet" href="viewer.css">',()=>'<style>'+read('viewer.css')+'</style>').replace('<script src="viewer.js"></script>',()=>'<script>'+src.replaceAll('</script','<\\/script')+'</script><!-- '+license.replaceAll('--','- -')+' -->')
writeFileSync('Quantor IFC.html',single.replace(/[ \t]+$/gm,''))
