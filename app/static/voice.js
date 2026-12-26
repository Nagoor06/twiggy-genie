"use strict";

// Use actual speech recognition for barge-in. An amplitude spike, cough, or
// provisional transcript must never cancel a reply or execute a command.
function createVoice({send, busy, notify, ready}) {
  const mic=document.querySelector("#mic"), prompt=document.querySelector("#prompt");
  const audio=document.querySelector("#audio"), bar=document.querySelector("#voice-bar");
  const status=document.querySelector("#voice-state"), hints=document.querySelector("#voice-hint");
  const Recognition=window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth=window.speechSynthesis;
  let active=false, speaker=false, audioChosen=false, recognizer=null, speech=null;
  let restart, idle, speechTimer, emptyTurns=0, pending="", spoken="", echoUntil=0;
  let allowBarge=true, lastSpeechStart=0;

  const clean=s=>s.toLowerCase().replace(/[^\p{L}\p{N} ]/gu," ").replace(/\s+/g," ").trim();
  const filler=/^(?:um+|uh+|ah+|hmm+|mm+|er+|ahem|noise|[hm])(?:\s+(?:um+|uh+|ah+|hmm+|mm+|er+))*$/i;
  const endCommand=/^(?:stop listening|stop voice|turn (?:the )?mic off|end voice chat)$/i;
  function echo(phrase) {
    if(!speech && performance.now()>echoUntil)return false;
    const normalized=clean(phrase), line=clean(spoken);
    if(!normalized)return true;
    const words=normalized.split(" "), known=new Set(line.split(" "));
    // During playback, suppress likely speaker leakage. Once playback ends,
    // a short answer may deliberately repeat a choice the assistant just read.
    if(speech && (" "+line+" ").includes(" "+normalized+" "))return true;
    if(!speech && words.length<4)return false;
    if(normalized===line)return true;
    const overlap=words.filter(w=>known.has(w)).length;
    return words.length>=3 && overlap/words.length>=.85 &&
      (Boolean(speech) || overlap/Math.max(known.size,1)>=.7);
  }
  function show(label,state,text=""){
    bar.hidden=!active;
    document.querySelector("#talk-now span").textContent=active?"End voice":"Talk to Genie";
    bar.dataset.state=state;
    status.textContent=label;
    hints.textContent=text || (state==="listen"?pending||"Say “stop listening” to end":"");
    mic.classList.toggle("listening",active);
    mic.setAttribute("aria-pressed",String(active));
    mic.title=active?"End voice chat":"Start hands-free voice chat";
    mic.setAttribute("aria-label",mic.title);
  }
  function setSpeaker(on){
    speaker=Boolean(on&&synth);
    audio.setAttribute("aria-pressed",String(speaker));
    audio.querySelector("span").textContent=speaker?"Read aloud on":"Read aloud off";
  }
  function quiet(){
    clearTimeout(speechTimer);
    if(!speech)return;
    speech.onend=speech.onerror=null;
    speech=null;
    echoUntil=performance.now()+400;
    synth.cancel();
  }
  function pause(){
    clearTimeout(restart);
    const old=recognizer; recognizer=null;
    if(old){
      old.onresult=old.onstart=old.onend=old.onerror=null;
      try{old.abort();}catch{}
    }
  }
  function stop(reason){
    active=false; pause(); quiet();
    clearTimeout(idle);
    if(!audioChosen)setSpeaker(false);
    show("","off");
    if(reason)notify(reason);
  }
  function armIdle(){
    clearTimeout(idle);
    idle=setTimeout(()=>stop("Voice stopped after 90 seconds of inactivity."),90000);
  }
  function resume(delay=0){
    clearTimeout(restart);
    if(!active||busy()||recognizer||(speech&&!allowBarge))return;
    if(document.hidden||document.querySelector("dialog[open]"))return stop();
    if(!speech)show("Getting ready","wait");
    restart=setTimeout(listen,delay);
  }
  function listen(){
    if(!active||busy()||recognizer||(speech&&!allowBarge))return;
    if(document.hidden||document.querySelector("dialog[open]"))return stop();
    let rec, heardFinal=false;
    const started=Date.now();
    const openedDuringSpeech=Boolean(speech);
    function retry(delay=0){
      if(rec!==recognizer)return;
      pause();
      resume(delay);
    }
    try{
      rec=new Recognition();
      rec.lang="en-IN";
      rec.continuous=false;
      rec.interimResults=true;
      rec.maxAlternatives=1;
      recognizer=rec;
      rec.onstart=()=>{if(rec===recognizer&&!speech)show("Listening","listen");};
      rec.onresult=event=>{
        if(rec!==recognizer||!active||busy())return;
        const results=Array.from(event.results);
        const phrase=results.map(item=>item[0].transcript).join(" ").trim();
        const normalized=clean(phrase);
        if(results.every(item=>item.isFinal))heardFinal=true;
        if(!normalized||filler.test(normalized)||echo(phrase))return;
        // Do not cut off a reply for a low-confidence or unfinished hypothesis.
        if(!results.every(x=>x.isFinal)){
          if(!speech)show("Listening","listen",phrase);
          return;
        }
        const confidence=results.at(-1)?.[0]?.confidence;
        if(speech && ((confidence>0 && confidence<.55) || performance.now()-lastSpeechStart<180))return;
        if(phrase.length>prompt.maxLength){retry();notify("Try a shorter request.");return;}
        if(endCommand.test(normalized))return stop("Voice chat ended.");
        armIdle();
        emptyTurns=0;
        // Keep the complete final utterance, including its first word. Abort
        // recognition before dispatch so late/duplicate browser events cannot send it.
        pause(); quiet();
        send(phrase,true);
      };
      rec.onerror=event=>{
        if(rec!==recognizer||!active)return;
        const error=event.error;
        if(["no-speech","aborted","network","audio-capture"].includes(error)){
          if(speech && (error==="audio-capture"||error==="aborted"||error==="network")){
            // Some platforms cannot listen while synthesizing. Finish this reply,
            // then automatically resume; do not stop the session or replay commands.
            allowBarge=false;pause();return;
          }
          emptyTurns++;
          if(emptyTurns>=6 && error!=="no-speech")return stop("Voice connection unavailable. Tap the mic to reconnect.");
          retry(Math.min(1500, (error==="no-speech"?100:250)*Math.min(emptyTurns,6)));
          return;
        }
        const errors={
          "not-allowed":"Microphone access is off. Allow it in your browser settings or type instead.",
          "service-not-allowed":"Voice recognition is unavailable in this browser.",
          "language-not-supported":"English (India) voice input isn’t supported on this device."
        };
        stop(errors[error]||"Voice session interrupted. Tap the mic to restart.");
      };
      rec.onend=()=>{
        if(rec!==recognizer)return;
        recognizer=null;
        emptyTurns=!heardFinal && Date.now()-started<750?emptyTurns+1:0;
        if(speech&&openedDuringSpeech&&emptyTurns>=3){allowBarge=false;return;}
        if(emptyTurns>=7)return stop("Your browser paused the mic. Tap it to resume.");
        resume(emptyTurns?Math.min(900,80*emptyTurns):0);
      };
      rec.start();
    }catch{
      recognizer=null;
      if(speech){allowBarge=false;return;}
      if(++emptyTurns<5)return resume(150*emptyTurns);
      stop("Couldn’t start the microphone. Check permissions or type instead.");
    }
  }
  function thinking(){
    pause();quiet();
    if(active){armIdle();show("Thinking","wait","Working on your request…");}
  }
  function reply(result){
    if(!result){
      if(active)stop("Connection interrupted. Check your cart and orders before trying again.");
      return;
    }
    const second=result.kind==="reconfirm"||result.second||result.confirmation_step===2;
    const confirmation=["preview","voice_check","reconfirm"].includes(result.kind);
    pending=confirmation?(second?"Final check: say yes or confirm total":"Say yes or confirm order"):"";
    if(!confirmation&&result.suggestions?.length)pending="Try “"+result.suggestions[0]+"”";
    if(result.kind==="switch")pending="Say “replace cart” or “keep cart”";
    if(result.options?.length)pending="Say a dish name or number";
    if(result.restaurants?.length)pending="Say a restaurant name or number";
    if(active){armIdle();emptyTurns=0;}
    if(!speaker||!synth||document.hidden)return resume();
    quiet();
    let line=result.text.replaceAll("₹","rupees ");
    if(result.kind==="switch"){
      // Offer the choice without reading the exact command into the open mic.
      line=line.replace(/keep both carts/gi,"have separate baskets at both restaurants");
    }
    if(result.options?.length){
      const names=result.options.slice(0,3).map((d,i)=>(i+1)+". "+d.name+", "+(d.price*result.portions)+" rupees.");
      line=names.join(" ")+" Which one?";
    }else if(result.restaurants?.length){
      line=result.restaurants.slice(0,3).map((r,i)=>(i+1)+". "+r.name+", "+r.eta_minutes+" minutes.").join(" ")+" Which restaurant?";
    }
    if(confirmation){
      const cart=result.cart||result.basket;
      if(cart?.items?.length){
        // Never synthesize affirmative command phrases, even when the mic is open.
        line=(second?"Final check. ":"Order review. ")+cart.items.map(d=>d.quantity+" "+d.name).join(", ")+
          " from "+cart.restaurant.name+", "+cart.total+" rupees. "+
          (second?"Shall I submit it?":"Is that correct?");
      }
    }
    const utterance=new SpeechSynthesisUtterance(line);
    speech=utterance;spoken=line;lastSpeechStart=performance.now();
    utterance.lang="en-IN";
    utterance.rate=1.12;
    function end(){
      if(speech!==utterance)return;
      speech=null;echoUntil=performance.now()+400;
      clearTimeout(speechTimer);
      emptyTurns=0;
      if(recognizer&&active)show("Listening","listen");
      else resume();
    }
    utterance.onend=end;
    utterance.onerror=()=>{
      if(speech!==utterance)return;
      notify("Read aloud unavailable. You can still use the mic.");
      setSpeaker(false);end();
    };
    speechTimer=setTimeout(()=>{quiet();if(recognizer&&active)show("Listening","listen");else resume();},
      Math.min(60000,4000+line.length*100));
    if(active)show("Speaking","speak",allowBarge?"Speak to interrupt":"Listening resumes after reply");
    try{
      synth.speak(utterance);
      // Start recognition while speaking, not in response to a sound-level spike.
      if(active&&allowBarge)resume();
    }catch{utterance.onerror();}
  }
  mic.onclick=()=>{
    if(active)return stop("Voice chat ended.");
    if(!ready()||busy())return notify("Wait for Genie to finish, then tap the mic.");
    if(!Recognition)return notify("This browser doesn’t support speech input. You can still type.");
    if(prompt.value.trim())return notify("Send or clear your draft before starting voice chat.");
    prompt.blur();quiet();
    if(!audioChosen)setSpeaker(true);
    active=true;allowBarge=true;emptyTurns=0;echoUntil=0;
    armIdle();show("Getting ready","wait");
    listen();
  };
  audio.onclick=()=>{
    if(!synth)return notify("Read aloud isn’t supported here.");
    audioChosen=true;setSpeaker(!speaker);
    if(!speaker){quiet();if(recognizer&&active)show("Listening","listen");else resume();}
  };
  prompt.addEventListener("focus",()=>{if(active)stop();});
  document.addEventListener("visibilitychange",()=>{if(document.hidden)stop();});
  window.addEventListener("pagehide",()=>stop());
  document.addEventListener("keydown",e=>{if(e.key==="Escape"&&active)stop();});
  show("","off");setSpeaker(false);
  return {stop,thinking,reply,clear:()=>{pending="";stop();}};
}
