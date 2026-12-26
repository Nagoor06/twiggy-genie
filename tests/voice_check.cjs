// Deterministic voice-state regression tests; no physical mic or browser required.
const test=require("node:test"), assert=require("node:assert/strict"), vm=require("node:vm");
const fs=require("node:fs");
const source=fs.readFileSync("app/static/voice.js","utf8");

function setup(){
  const elements=new Map(), sent=[], notifications=[];
  let reading=null, listening=null, busy=false, nextId=0, now=1000, starts=0;
  const timers=new Map();
  const elem=()=>({hidden:false,textContent:"",dataset:{},classList:{toggle(){}},
    setAttribute(){},querySelector(){return this.span??=elem();},addEventListener(){},
    value:"",maxLength:1000,blur(){}});
  const document={hidden:false,querySelector(id){
    if(id==="dialog[open]")return null;
    if(!elements.has(id))elements.set(id,elem());
    return elements.get(id);
  },addEventListener(){}};
  const window={addEventListener(){},SpeechRecognition:class{
    start(){assert.equal(listening,null,"two live recognizers");listening=this;starts++;this.onstart();}
    abort(){if(listening===this)listening=null;}
  },speechSynthesis:{speak(u){assert.equal(reading,null,"two spoken replies");reading=u;},cancel(){reading=null;}}};
  const context=vm.createContext({document,window,SpeechSynthesisUtterance:class{constructor(text){this.text=text;}},
    performance:{now:()=>now},setTimeout(fn,ms){const id=++nextId;timers.set(id,{fn,at:now+ms});return id;},
    clearTimeout:id=>timers.delete(id)});
  vm.runInContext(source,context);
  const voice=context.createVoice({send:(text,flag)=>{assert.equal(flag,true);sent.push(text);busy=true;voice.thinking();},
    ready:()=>true,busy:()=>busy,notify:x=>notifications.push(x)});
  const tick=(ms=0)=>{
    now+=ms;
    while(true){
      const due=[...timers.entries()].filter(([,x])=>x.at<=now).sort((a,b)=>a[1].at-b[1].at)[0];
      if(!due)break;
      timers.delete(due[0]);due[1].fn();
    }
  };
  function say(text,final=true,confidence=.98){
    assert.ok(listening,"not listening");
    const rec=listening, ended=rec.onend;
    const result=[{transcript:text,confidence}];result.isFinal=final;
    rec.onresult({results:[result]});
    if(final){if(listening===rec)listening=null;ended();}
    tick(100);
  }
  const cart={items:[{name:"Masala Dosa",quantity:1}],restaurant:{name:"Tiffin Express"},total:250,address:"City centre",city:"Bengaluru"};
  return {voice,cart,sent,notifications,tick,say,starts:()=>starts,
    reading:()=>reading,listening:()=>listening,state:()=>document.querySelector("#voice-state").textContent,
    mic:()=>document.querySelector("#mic").onclick(),
    reply(result){busy=false;voice.reply(result);tick();},
    finish(){const u=reading;assert.ok(u);reading=null;u.onend();tick();},
    error(error){assert.ok(listening);listening.onerror({error});tick(600);}};
}

test("silence, background-like filler, interim, low-confidence and echo never interrupt; a command does",()=>{
  const v=setup();v.mic();v.say("Show options");
  v.reply({kind:"options",text:"Choose by name or number",portions:1,options:[{name:"Dosa",price:100}]});
  const first=v.reading();
  assert.ok(first&&v.listening());
  v.say("uh",false); v.say("hmm");
  v.say("show"); v.say("background conversation");
  assert.equal(v.reading(),first);
  v.say("more options",true,.25);
  assert.equal(v.reading(),first);
  v.say(first.text);
  assert.equal(v.reading(),first);
  v.say("more options",false);
  assert.equal(v.reading(),first);
  v.say("more options");
  assert.equal(v.reading(),null);
  assert.deepEqual(v.sent,["Show options","more options"]);
});

test("both approvals are forwarded only after their respective spoken summaries",()=>{
  const v=setup();v.mic();v.say("Order dosa");
  v.reply({kind:"preview",text:"Order preview",cart:v.cart,confirmations:2});
  // An early yes and an echo do not create an extra turn.
  v.say("yes");
  assert.deepEqual(v.sent,["Order dosa"]);
  v.finish();
  v.say("yes");
  v.reply({kind:"reconfirm",text:"Final check",second:true,total:250,cart:v.cart});
  assert.match(v.reading().text,/Final check.*250 rupees/);
  v.say("yes please",false); // no carry-over across end of playback
  v.finish();
  v.say("yes",true,.4); // low confidence
  assert.deepEqual(v.sent,["Order dosa","yes"]);
  v.say("Yes, please place the order");
  assert.deepEqual(v.sent,["Order dosa","yes","Yes, please place the order"]);
  v.reply({kind:"placed",text:"Order placed!"});
  v.finish();
  assert.equal(v.state(),"Listening");
  v.say("stop listening");
  assert.equal(v.listening(),null);
});

test("warm recognizer survives normal playback end, conflict falls back and network restarts",()=>{
  const v=setup();v.mic();v.say("hello");
  v.reply({kind:"clarify",text:"What would you like?"});
  const count=v.starts();v.finish();
  assert.equal(v.starts(),count,"no new mic start after normal playback");
  v.say("show restaurants");
  v.reply({kind:"restaurants",text:"Here are restaurants",restaurants:[{name:"Tiffin",eta_minutes:25}]});
  v.error("audio-capture");
  assert.ok(v.reading());
  assert.equal(v.listening(),null);
  v.finish();assert.ok(v.listening());
  v.error("network");assert.ok(v.listening());
  v.say("more options");
  assert.deepEqual(v.sent,["hello","show restaurants","more options"]);
});

test("an old recognizer cannot dispatch duplicate turns after a final result",()=>{
  const v=setup();v.mic();
  const rec=v.listening(), callback=rec.onresult;
  v.say("hello");
  const result=[{transcript:"confirm order",confidence:.99}];result.isFinal=true;
  callback({results:[result]});
  assert.deepEqual(v.sent,["hello"]);
});
