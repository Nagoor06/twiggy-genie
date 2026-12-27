"use strict";
(async function bootDemo(){
  const version=new URL(document.currentScript.src).search;
  const sandbox=new URLSearchParams(location.search).get("demo")==="1";
  const worker=sandbox?new Worker("pages/worker.js"+version):null;
  const pending=new Map();
  let sequence=0;
  let failed=false;
  function fail(){
    failed=true;
    worker?.terminate();
    for(const {reject} of pending.values())reject(new Error("Reload the demo to start over."));
    pending.clear();
    const opening=document.querySelector("#opening");
    if(!opening)return;
    opening.querySelector("h1").textContent="Genie couldn’t load";
    opening.querySelector("p").textContent="Check your connection or open the full app directly.";
    opening.querySelector("progress").hidden=true;
    opening.querySelector("a").hidden=false;
  }
  const ready=!sandbox?Promise.resolve():new Promise((resolve,reject)=>{
    const timeout=setTimeout(()=>reject(Error("Startup timed out")),120000);
    worker.onerror=()=>{clearTimeout(timeout);fail();reject(Error("Worker could not start"));};
    worker.onmessage=({data:reply})=>{
      if(!reply.id){
        clearTimeout(timeout);
        if(reply.ready)resolve();
        else reject(Error(reply.error));
        return;
      }
      pending.get(reply.id)?.resolve(reply);
    };
  });

  async function request(url,{method="GET",body,signal}={}){
    if(failed)throw Error("Reload the demo to start over.");
    const id=++sequence;
    const abort=()=>pending.get(id)?.reject(signal.reason);
    try {
      signal?.throwIfAborted();
      const reply=await new Promise((resolve,reject)=>{
        pending.set(id,{resolve,reject});
        signal?.addEventListener("abort",abort,{once:true});
        worker.postMessage({id,payload:{url,method,body:body?JSON.parse(body):null}});
      });
      if(reply.error)return Response.json({detail:reply.error},{status:400});
      if(url==="/api/chat"){
        const stream=reply.data.map(([kind,data])=>"event: "+kind+"\ndata: "+JSON.stringify(data)+"\n\n");
        return new Response(stream.join(""),{headers:{"Content-Type":"text/event-stream"}});
      }
      return Response.json(reply.data);
    } finally {
      pending.delete(id);
      signal?.removeEventListener("abort",abort);
    }
  }

  // Read status locally. The shared UI closes the watcher on a terminal state.
  function watch(orderId){
    const events=new EventTarget();
    let timer,closed=false;
    events.close=()=>{closed=true;clearTimeout(timer);};
    async function poll(){
      try {
        const reply=await request("/api/orders/"+orderId);
        if(!reply.ok)throw Error("Tracking stopped");
        const data=await reply.text();
        if(!closed)events.dispatchEvent(new MessageEvent("status",{data}));
        if(!closed)timer=setTimeout(poll,2000);
      } catch {
        events.close();
        events.readyState=EventSource.CLOSED;
        events.onerror?.();
      }
    }
    poll();
    return events;
  }

  async function template(){
    const response=await fetch("app/static/index.html"+version);
    if(!response.ok)throw Error("Missing UI");
    const markup=(await response.text()).replaceAll('"/static/','"app/static/');
    return new DOMParser().parseFromString(markup,"text/html");
  }
  try {
    const [page]=await Promise.all([template(),ready]);
    if(sandbox){
      window.twiggyDemo={request,watch};
      const account=page.querySelector("#account");
      account.title="Guest sandbox";
      account.setAttribute("aria-label",account.title);
      page.querySelector(".under span").lastChild.textContent="Guest sandbox";
      const link=document.createElement("a");
      link.href="./";
      link.textContent="Open full app";
      page.querySelector("#login").append(link);
    }else{
      window.twiggyServer="https://twiggy-genie-nagoor06.onrender.com";
    }
    document.body.prepend(...Array.from(page.body.childNodes));
    for(const source of page.querySelectorAll("script[src]")){
      await new Promise((resolve,reject)=>{
        const script=document.createElement("script");
        script.src=source.getAttribute("src");
        script.onload=resolve;
        script.onerror=reject;
        document.head.append(script);
      });
    }
    document.querySelector("#opening").remove();
  } catch(error) {
    console.error(error);
    fail();
  }
})().catch(error=>{
  console.error(error);
  document.querySelector("#opening p").textContent="Check your connection or open the full app directly.";
});
