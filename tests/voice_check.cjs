// Deterministic voice-state regression tests; no physical mic or browser required.
const test=require("node:test"), assert=require("node:assert/strict"), vm=require("node:vm");
const fs=require("node:fs");
const source=fs.readFileSync("app/static/voice.js","utf8");

function setup({silentStart=false}={}){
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
    start(){assert.equal(listening,null,"two live recognizers");listening=this;starts++;if(!silentStart)this.onstart();}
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
  return {voice,cart,sent,notifications,tick,say,starts:()=>starts,synth:window.speechSynthesis,
    hint:()=>document.querySelector("#voice-hint").textContent,
    reading:()=>reading,listening:()=>listening,state:()=>document.querySelector("#voice-state").textContent,
    mic:()=>document.querySelector("#mic").onclick(),
    reply(result){busy=false;voice.reply(result);tick();},
    mute(){document.querySelector("#audio").onclick();},
    finish(wait=250){const u=reading;assert.ok(u);reading=null;u.onend();tick(wait);},
    error(error){assert.ok(listening);listening.onerror({error});tick(600);}};
}

test("silence, filler, interim and low-confidence results never interrupt; a distinct command does",()=>{
  const v=setup();v.mic();v.say("enable interruptions");v.say("Show options");
  v.reply({kind:"options",text:"Choose by name or number",portions:1,options:[{name:"Dosa",price:100}]});
  const first=v.reading();
  assert.ok(first&&v.listening());
  v.say("uh",false); v.say("hmm");
  v.say("show"); v.say("background conversation");
  assert.equal(v.reading(),first);
  v.say("more options",true,.25);
  assert.equal(v.reading(),first);
  v.say("more options",false);
  assert.equal(v.reading(),first);
  v.say("more options");
  assert.equal(v.reading(),null);
  assert.deepEqual(v.sent,["Show options","more options"]);
});

test("both approvals are forwarded only after their respective spoken summaries",()=>{
  const v=setup();v.mic();v.say("enable interruptions");v.say("Order dosa");
  v.reply({kind:"preview",text:"Order preview",cart:v.cart,confirmations:2});
  // Even with interruptions enabled, there is no live mic for an early approval.
  assert.equal(v.listening(),null);
  assert.deepEqual(v.sent,["Order dosa"]);
  v.finish();
  v.say("yes");
  v.reply({kind:"reconfirm",text:"Final check",second:true,total:250,cart:v.cart});
  assert.match(v.reading().text,/Final check.*250 rupees/);
  assert.equal(v.listening(),null);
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

test("normal playback gets a fresh recognizer, conflict falls back and network restarts",()=>{
  const v=setup();v.mic();v.say("enable interruptions");v.say("hello");
  v.reply({kind:"clarify",text:"What would you like?"});
  const count=v.starts();v.finish();
  assert.equal(v.starts(),count+1,"start exactly one fresh mic after playback");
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

function finalResult(transcript){
  const result=[{transcript,confidence:.99}];result.isFinal=true;
  return {results:[result]};
}

test("playback callbacks cannot send a partial, misheard or late reply, even without speechstart",()=>{
  for(const leave of ["end","error","mute","timeout"]){
    const v=setup();v.mic();v.say("enable interruptions");v.say("Show options");
    v.reply({kind:"clarify",text:"Dosa, 100 rupees. Which would you like?"});
    const old=v.listening(), result=old.onresult, ended=old.onend, error=old.onerror;
    const line=v.reading().text;
    if(leave==="end")v.finish(0);
    if(leave==="error"){v.reading().onerror();v.tick();}
    if(leave==="mute")v.mute();
    if(leave==="timeout")v.tick(46000);
    assert.equal(v.listening(),null,leave);
    result(finalResult("would you like"));
    v.tick(1200);
    const fresh=v.listening();
    assert.ok(fresh && fresh!==old,leave);
    result(finalResult(line));
    result(finalResult("one dosa hundred rupees which one you like"));
    error({error:"not-allowed"});ended();
    assert.equal(v.listening(),fresh);
    v.say("the second one");
    assert.deepEqual(v.sent,["Show options","the second one"],leave);
  }
});

test("speaker leakage switches to turn-taking and new sessions default to turn-taking",()=>{
  for(const echo of ["Here are the choices. One. Dosa, 100 rupees. Which would you like?",
                    "order one dosa for a hundred rupees"]){
    const v=setup();v.mic();v.say("enable interruptions");v.say("Show options");
    v.reply({kind:"options",text:"Choose",portions:1,options:[{name:"Dosa",price:100}]});
    v.say(echo);
    assert.ok(v.reading());assert.equal(v.listening(),null);
    v.finish();v.say("the first one");
    v.reply({kind:"preview",text:"Preview",cart:v.cart});
    assert.equal(v.listening(),null);
    v.finish();v.say("yes");
    v.reply({kind:"voice_check",text:"Final check",second:true,cart:v.cart});
    assert.equal(v.listening(),null);
    v.finish();v.say("yes");
    assert.deepEqual(v.sent,["Show options","the first one","yes","yes"]);
    v.reply({kind:"placed",text:"Placed"});v.finish();
    v.mic();v.mic();v.say("Show restaurants");
    v.reply({kind:"clarify",text:"Which city?"});
    assert.ok(v.reading());assert.equal(v.listening(),null);
  }
});

test("a trailing fragment on the new mic is ignored, and stopping cancels the delayed restart",()=>{
  const v=setup();v.mic();v.say("Show restaurants");
  v.reply({kind:"clarify",text:"Which menu would you like?"});
  v.finish();v.tick(700);v.say("would you like");
  assert.deepEqual(v.sent,["Show restaurants"]);
  v.say("show options");
  v.reply({kind:"clarify",text:"Which one?"});
  v.finish(0);v.mic();v.tick(2000);
  assert.equal(v.listening(),null);
  assert.deepEqual(v.sent,["Show restaurants","show options"]);
});

test("a fresh command can repeat a full dish name or use the same words as a suggestion",()=>{
  for(const choice of ["Hyderabad Chicken Biryani Special","I would like one masala dosa","add one masala dosa","one"]){
    const v=setup();v.mic();v.say("enable interruptions");v.say("Show options");
    v.reply({kind:"options",text:"Options",portions:1,options:[
      {name:"Masala Dosa",price:180},{name:"Hyderabad Chicken Biryani Special",price:290}]});
    v.finish();v.say(choice);
    assert.deepEqual(v.sent,["Show options",choice]);
  }
});

test("an old recognizer cannot dispatch duplicate turns after a final result",()=>{
  const v=setup();v.mic();
  const rec=v.listening(), callback=rec.onresult;
  v.say("hello");
  const result=[{transcript:"confirm order",confidence:.99}];result.isFinal=true;
  callback({results:[result]});
  assert.deepEqual(v.sent,["hello"]);
});

test("default session never runs recognition over speech, including a delayed audio drain",()=>{
  const v=setup();v.mic();v.say("Show options");
  v.reply({kind:"options",text:"Options",portions:1,
    options:["Dosa","Idli","Puri","Vada"].map(name=>({name,price:85})),
    conversation:{state:"dishes",hint:"Choose a dish"}});
  assert.match(v.reading().text,/4. Vada/);
  assert.equal(v.listening(),null);
  v.synth.speaking=true;v.finish();v.tick(300);
  assert.equal(v.listening(),null);
  v.synth.speaking=false;v.tick(250);
  assert.equal(v.hint(),"Choose a dish");
  v.tick(3200);v.say("would you like");
  v.say("fourth one");assert.deepEqual(v.sent,["Show options","fourth one"]);
});

test("a temporary mic failure retries without replay, persistent failures stop cleanly",()=>{
  for(const reason of ["audio-capture","network","aborted"]){
    const v=setup();v.mic();v.say("order dosa");
    v.reply({kind:"preview",text:"Preview",cart:v.cart});v.finish();
    v.error(reason);assert.ok(v.listening());
    v.say("yes");v.reply({kind:"voice_check",text:"Final",second:true,cart:v.cart});v.finish();
    for(let n=0;n<4;n++){v.error(reason);v.tick(1000);}
    assert.equal(v.listening(),null);
    assert.equal(v.notifications.length,1);
    assert.deepEqual(v.sent,["order dosa","yes"]);
    v.mic();assert.ok(v.listening());
  }
});

test("missing recognition start event recovers, and stop invalidates all pending retries",()=>{
  const v=setup({silentStart:true});v.mic();
  const stale=v.listening().onresult;
  v.tick(8100);v.tick(300);assert.equal(v.starts(),2);
  stale(finalResult("confirm order"));assert.deepEqual(v.sent,[]);
  v.mic();v.tick(15000);assert.equal(v.starts(),2);assert.equal(v.listening(),null);
});

test("stray letters, playback and unclear replies cannot confirm a cart change",()=>{
  const v=setup();v.mic();v.say("enable interruptions");
  v.say("S");v.tick(300);
  assert.deepEqual(v.sent,[]);
  v.say("Delete the card");
  v.reply({kind:"clarify",text:"Should I clear your food cart? Say yes or no.",conversation:{state:"clear_confirm"}});
  assert.equal(v.listening(),null);
  const spoken=v.reading().text;
  assert.doesNotMatch(spoken,/\byes\b/i);
  v.finish();
  v.say(spoken);v.tick(300);
  v.say("yes",true,.3);v.tick(300);
  v.say("Clear card",true,.2);v.tick(300);
  assert.deepEqual(v.sent,["Delete the card"]);
  v.say("Clear card");
  assert.deepEqual(v.sent,["Delete the card","Clear card"]);
});
