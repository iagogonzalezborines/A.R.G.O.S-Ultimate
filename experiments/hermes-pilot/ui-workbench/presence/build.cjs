// Existing pinned build toolchain only; no package download or vendor change.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const modules=path.resolve(process.argv[2]||path.join(__dirname,'../../source/node_modules')),pin=JSON.parse(fs.readFileSync(path.join(__dirname,'../viewer/pin.json')));
for(const name of ['three','esbuild'])if(JSON.parse(fs.readFileSync(path.join(modules,name,'package.json'))).version!==pin[name])throw Error('Unreviewed build dependency '+name);
const output=path.join(__dirname,'../dist/mechanism.bundle.js');require(modules+'/esbuild').buildSync({entryPoints:[path.join(__dirname,'engine.js')],outfile:output,bundle:true,minify:true,format:'esm',nodePaths:[modules],legalComments:'eof'});
const result={three:pin.three,esbuild:pin.esbuild,sha256:crypto.createHash('sha256').update(fs.readFileSync(output)).digest('hex'),bytes:fs.statSync(output).size,renderer:'three-canvas-perspective'};fs.writeFileSync(path.join(__dirname,'pin.json'),JSON.stringify(result,null,2)+'\n');console.log(JSON.stringify(result));
