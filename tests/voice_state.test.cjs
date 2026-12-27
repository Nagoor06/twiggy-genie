// No microphone needed: verify the real voice controller with synthetic browser events.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const script=fs.readFileSync("app/static/voice.js","utf8");
const settle=(ms=15)=>new Promise(resolve=>setTimeout(resolve,ms));

function harness() {
  let rec=null, speech=null, calls=[], notices=[], started=0, now=1000;
  const els=new Map();
  function el(key){
    if(!els.has(key))els.set(key,{hidden:false,value:"",maxLength:1000,dataset:{},
      classList:{toggle(){}},setAttribute(){},addEventListener(){},blur(){},querySelector:()=>el(key+" span")});
    return els.get(key);
  }
  const doc={hidden:false,querySelector:key=>key==="dialog[open]"?null:el(key),addEventListener(){}};
  let busy=false, voice;
  class Recognition {
    start(){assert.equal(rec,null,"overlapping recognizers");rec=this;started++;this.onstart();}
    abort(){if(rec===this)rec=null;}
  }
  class Utterance {constructor(text){this.text=text;}}
  const synth={speak(u){speech=u;},cancel(){speech=null;}};
  const ctx=vm.createContext({window:{SpeechRecognition:Recognition,speechSynthesis:synth,addEventListener(){}},
    document:doc,SpeechSynthesisUtterance:Utterance,setTimeout,clearTimeout,performance:{now:()=>now}});
  vm.runInContext(script,ctx);
  voice=ctx.createVoice({send:(phrase,fromVoice)=>{assert.equal(fromVoice,true);calls.push(phrase);busy=true;voice.thinking();},
    ready:()=>true,busy:()=>busy,notify:m=>notices.push(m)});
  function say(words,final=true,confidence=.95){
    assert.ok(rec,"mic unavailable");
    now+=250;
    const r=rec, result=[{transcript:words,confidence}];result.isFinal=final;
    const end=r.onend;
    r.onresult({results:[result]});
    if(final){if(rec===r)rec=null;end?.();}
  }
  function reply(result){busy=false;voice.reply(result);}
  async function done(){
    const u=speech;speech=null;u.onend();
    assert.equal(rec,null,"retire the playback mic before listening");
    await settle(250);now+=250;
    assert.ok(rec,"listening resumes automatically");
  }
  return {voice,el,say,reply,done,calls,notices,get rec(){return rec;},get speech(){return speech;},get started(){return started;},
    start:()=>el("#mic").onclick(),stop:()=>voice.stop()};
}
test("Only recognized final commands barge in; echo, noise and interim hypotheses do not", async()=>{
  const h=harness();
  try {
    h.start();h.say("enable interruptions");await settle();h.say("Show restaurants");
    h.reply({kind:"restaurants",text:"Restaurants",restaurants:[{name:"Tiffin Express",eta_minutes:20}]});
    await settle();
    assert.ok(h.rec&&h.speech);
    const spoken=h.speech;
    h.say("hmm");await settle(120);
    assert.equal(h.speech,spoken);
    h.say("change",false);
    assert.equal(h.speech,spoken);
    h.say("change my city",true,.2);await settle(120);
    assert.equal(h.speech,spoken);
    assert.deepEqual(h.calls,["Show restaurants"]);
    h.say("Show only spicy dishes");assert.equal(h.speech,null);
    assert.deepEqual(h.calls,["Show restaurants","Show only spicy dishes"]);
    h.reply({kind:"clarify",text:"Which spicy dish would you like?"});
    const next=h.speech;
    h.say(next.text,false);
    assert.equal(h.speech,next);
    assert.equal(h.rec,null);
    await h.done();
    assert.deepEqual(h.calls,["Show restaurants","Show only spicy dishes"]);
  }finally{h.stop();}
});
test("Two voice confirmation turns, automatic resume and no duplicates from late end events",async()=>{
  const h=harness();
  const cart={items:[{quantity:1,name:"Dosa"}],restaurant:{name:"Tiffin Express"},total:150};
  try{
    h.start();h.say("Order a dosa");
    h.reply({kind:"preview",text:"preview",cart});await settle();
    assert.match(h.speech.text,/Is that correct/);
    await h.done();
    h.say("Yes please");assert.deepEqual(h.calls,["Order a dosa","Yes please"]);
    h.reply({kind:"voice_check",second:true,confirmation_step:2,text:"Final check",cart});await settle();
    assert.match(h.speech.text,/150 rupees/);assert.match(h.speech.text,/Shall I submit it/);
    await h.done();h.say("Yes place the order");
    assert.deepEqual(h.calls,["Order a dosa","Yes please","Yes place the order"]);
    h.reply({kind:"placed",text:"Order placed"});await h.done();
    assert.ok(h.rec);assert.equal(h.el("#voice-state").textContent,"Listening");
  }finally{h.stop();}
});
test("Recover transient recognizer errors and fall back on devices with no duplex audio",async()=>{
  const h=harness();
  try{
    h.start();h.say("enable interruptions");await settle();h.rec.onerror({error:"network"});
    await settle(300);assert.ok(h.rec);
    h.say("Show options");h.reply({kind:"clarify",text:"Which dish?"});await settle();
    h.rec.onerror({error:"audio-capture"});assert.equal(h.rec,null);
    assert.ok(h.speech);await h.done();
    h.say("stop listening");assert.equal(h.rec,null);assert.equal(h.el("#voice-bar").hidden,true);
  }finally{h.stop();}
});
test("A failed API turn stops rather than replaying a potentially completed mutation",()=>{
  const h=harness();try{
    h.start();h.say("confirm order");h.reply(undefined);
    assert.equal(h.rec,null);assert.equal(h.el("#voice-bar").hidden,true);
    assert.deepEqual(h.calls,["confirm order"]);assert.match(h.notices.at(-1),/Check your cart and orders/);
  }finally{h.stop();}
});


test("Accept a quick reply that repeats a short choice after speech ends", async()=>{
  const h=harness();
  try{
    h.start();h.say("Show choices");
    h.reply({kind:"clarify",text:"Do you want to keep both carts?"});await settle();
    await h.done();h.say("keep both carts");
    assert.deepEqual(h.calls,["Show choices","keep both carts"]);
  }finally{h.stop();}
});
