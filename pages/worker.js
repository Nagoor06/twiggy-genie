"use strict";
// Keep Python and SQLite off the main thread so speech callbacks stay responsive.
const cdn="https://cdn.jsdelivr.net/pyodide/v0.29.3/full/";
async function read(path) {
  const response=await fetch("../"+path+self.location.search);
  if(!response.ok)throw Error("Missing file "+path);
  return response.text();
}
async function start() {
  importScripts(cdn+"pyodide.js");
  const files=["data/restaurants.json","data/dishes.json",
    ...["catalog","store","commerce","language","matching","conversation","dialogue","agent"].map(name=>"app/"+name+".py")];
  const [py,source,adapter]=await Promise.all([
    loadPyodide({indexURL:cdn}),Promise.all(files.map(read)),read("pages/runtime.py")
  ]);
  await py.loadPackage(["pydantic","sqlite3"]);
  for(const folder of ["app","data"])py.FS.mkdir(folder);
  py.FS.writeFile("app/__init__.py","");
  files.forEach((file,i)=>py.FS.writeFile(file,source[i]));
  await py.runPythonAsync(adapter);
  const handle=py.globals.get("handle");
  let queue=Promise.resolve();
  self.onmessage=({data:{id,payload}})=>{
    // Serialize every mutation, including clicks that arrive during a chat turn.
    queue=queue.then(async()=>{
      try {
        const response=JSON.parse(await handle(JSON.stringify(payload)));
        self.postMessage({id,...response});
      } catch(error) {
        console.error(error);
        self.postMessage({id,error:"Check your cart and orders before trying again."});
      }
    });
  };
  self.postMessage({ready:true});
}
start().catch(error=>{
  console.error(error);
  self.postMessage({error:"Genie could not load. Check your network and reload."});
});
