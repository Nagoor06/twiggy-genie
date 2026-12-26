"use strict";

// Speech recognition runs alongside spoken replies on browsers that support it.
// Only a new, final, command-like transcript can interrupt playback. Sound
// amplitude, interim captions, and empty recognition sessions never send a turn.
function createVoice({send, busy, notify, ready}) {
  const mic=document.querySelector("#mic"), prompt=document.querySelector("#prompt");
  const audio=document.querySelector("#audio"), bar=document.querySelector("#voice-bar");
  const status=document.querySelector("#voice-state"), hints=document.querySelector("#voice-hint");
  const Recognition=window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth=window.speechSynthesis;
  let active=false, speaker=false, audioChosen=false, recognizer=null, speech=null;
  let restart, idle, speechTimer, started=0, failures=0, networkFailures=0;
  let playbackRecognition=true, pending="", checkout=false, echoText="", micReadyAt=0;
  const outputTailMs=220, echoWindowMs=2200;

  const words=text=>text.toLowerCase().replace(/[^a-z0-9 ]/g," ").replace(/\s+/g," ").trim();
  const echoWords=text=>words(text).replace(/\b[1-9]\b/g,n=>["","one","two","three","four","five","six","seven","eight","nine"][Number(n)]);
  const filler=/^(?:uh+|um+|hmm+|ah+|er+|okay|ok|mm+|noise|ahem|[.]+)(?:\s+(?:uh+|um+|hmm+|ah+|er+|mm+))*$/i;
  const endVoice=/^(?:stop listening|stop voice|turn (?:the )?mic off|end voice chat)$/;
  const approval=/^(?:(?:okay|ok|please) )*(?:yes\b|yeah\b|yep\b|sure\b|confirm\b|place (?:it|(?:my |the |this )?order)\b|go ahead\b|proceed\b)/;
  const command=/^(?:(?:hey genie|genie|please|wait|okay|ok|actually|no|yeah)[ ,]+)*(?:show|find|list|open|order|add|bring|get|give|send|want|i want|i would like|make|change|update|set|switch|swap|replace|keep|remove|delete|clear|review|check|track|cancel|compare|surprise)\s+\S/;
  const shortCommand=/^(?:more(?: options?| restaurants?)?|other (?:options?|restaurants?)|next(?: page)?|cheapest first|fastest first|(?:the |option |number )?(?:one|two|three|four|five|first|second|third|fourth|fifth|[1-9])(?: one| option| restaurant)?|not now|no|no thanks|stop|stop listening|stop voice|end voice chat|turn (?:the )?mic off)$/;
  function isEcho(text) {
    const normalized=echoWords(text), said=echoText;
    if(!normalized || !said)return false;
    if(normalized===said)return true;
    const tokens=normalized.split(" ");
    if(!speech){
      // On a fresh mic only the tail of the audio could still be audible.
      // Repeating an option or ordering a dish by its full name is expected.
      if(tokens.length<2 || shortCommand.test(normalized) || command.test(normalized))return false;
      if((" "+said).endsWith(" "+normalized))return true;
      if(tokens.length<4 || !said.endsWith(" "+tokens.slice(-2).join(" ")))return false;
    }
    const line=" "+said+" ";
    if(line.includes(" "+normalized+" "))return true;
    // Numbers, names and prices often get transcribed differently. A matching
    // word pair plus another match can identify a fragment of a longer reply.
    const echoed=new Set(said.split(" "));
    const overlap=tokens.filter(t=>echoed.has(t)).length;
    const pair=tokens.some((t,i)=>i>0 && line.includes(" "+tokens[i-1]+" "+t+" "));
    return overlap>=3 && (overlap/tokens.length>=.7 || (pair && overlap/tokens.length>=.4));
  }

  function show(label,state,text=""){
    bar.hidden=!active;
    document.querySelector("#talk-now span").textContent=active?"End voice":"Talk to Genie";
    bar.dataset.state=state;
    status.textContent=label;
    hints.textContent=text||(state==="listen"?pending||"Say “stop listening” to end":"");
    mic.classList.toggle("listening",active);
    mic.setAttribute("aria-pressed",String(active));
    mic.title=active?"End voice chat":"Start hands-free voice chat";
    mic.setAttribute("aria-label",mic.title);
  }
  function playbackStatus(){
    if(active)show("Speaking","speak",checkout?"Listen to the total, then approve or decline":
      playbackRecognition?"Speak a new command to interrupt":"Listening resumes after this reply");
  }
  function setSpeaker(on){
    speaker=Boolean(on&&synth);
    audio.setAttribute("aria-pressed",String(speaker));
    audio.querySelector("span").textContent=speaker?"Read aloud on":"Read aloud off";
  }
  function quiet(cancel=true){
    clearTimeout(speechTimer);
    if(!speech)return;
    // A final result can arrive seconds after the audio that produced it.
    // Retire the entire playback recognizer before changing back to input.
    pause();
    speech.onend=speech.onerror=null;
    speech=null;
    micReadyAt=performance.now()+outputTailMs;
    if(cancel)synth.cancel();
  }
  function pause(){
    clearTimeout(restart);
    const old=recognizer;
    recognizer=null;
    if(old){
      old.onresult=old.onstart=old.onend=old.onerror=null;
      try{old.abort();}catch{/* Browser already ended it. */}
    }
  }
  function stop(reason){
    active=false;
    pause();
    quiet();
    clearTimeout(idle);
    checkout=false;
    pending="";
    echoText="";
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
    if(!active||busy()||recognizer||(speech&&!playbackRecognition))return;
    if(document.hidden||document.querySelector("dialog[open]"))return stop();
    if(!speech)show("Getting ready","wait");
    restart=setTimeout(listen,speech?delay:Math.max(delay,micReadyAt-performance.now()));
  }
  function listen(){
    if(!active||busy()||recognizer||(speech&&!playbackRecognition))return;
    if(document.hidden||document.querySelector("dialog[open]"))return stop();
    let rec;
    try{
      rec=new Recognition();
      rec.lang="en-IN";
      rec.continuous=false;
      rec.interimResults=true;
      rec.maxAlternatives=1;
      recognizer=rec;
      started=performance.now();
      rec.onstart=()=>{
        if(rec!==recognizer)return;
        if(speech)playbackStatus();
        else show("Listening","listen");
      };
      rec.onresult=event=>{
        if(rec!==recognizer||!active||busy())return;
        const results=Array.from(event.results);
        const phrase=results.map(item=>item[0].transcript).join(" ").trim();
        const normalized=words(phrase);
        if(normalized)rec.hadResult=true;
        if(!normalized||filler.test(normalized))return;
        const during=Boolean(speech);
        const final=results.every(item=>item.isFinal);
        const confidence=results[results.length-1]?.[0]?.confidence;
        const uncertain=typeof confidence==="number"&&confidence>0&&confidence<.6;
        // Never treat Genie's speech as a user instruction. For barge-in, a
        // distinct actionable final transcript is required, not just a sound.
        if((during||performance.now()<micReadyAt+echoWindowMs)&&isEcho(normalized)){
          // Once the speakers leak back into this mic, take turns for the
          // rest of this session. Do not keep reopening it over every reply.
          if(normalized.includes(" ") && (final || normalized.split(" ").length>=4)){
            playbackRecognition=false;
            pause();
            if(during)playbackStatus();
            else resume();
          }
          return;
        }
        if(during){
          if(!final||uncertain||(!command.test(normalized)&&!shortCommand.test(normalized)&&!endVoice.test(normalized)))return;
          // A checkout approval must be a fresh utterance after the summary.
          // Other real instructions (including decline/change) may cut in.
          if(approval.test(normalized))return;
        }
        if(!final){
          if(!during)show("Listening","listen",phrase);
          return;
        }
        if(uncertain&&checkout&&approval.test(normalized)){
          show("Listening","listen","I didn't catch that. Please repeat your approval.");
          return;
        }
        pause();
        quiet();
        failures=networkFailures=0;
        armIdle();
        if(endVoice.test(normalized))return stop("Voice chat ended.");
        if(phrase.length>prompt.maxLength){
          notify("Try a shorter request.");
          return resume();
        }
        // Set busy synchronously in send(). Late callbacks from this recognizer
        // cannot dispatch a duplicate approval or replay a request.
        send(phrase,true);
      };
      rec.onerror=event=>{
        if(rec!==recognizer||!active)return;
        const err=event.error;
        pause();
        if(err==="no-speech"||err==="aborted"){
          return resume(80);
        }
        if(speech&&(err==="audio-capture"||err==="network")){
          // Some mobile engines cannot capture and synthesize at the same
          // time. Finish this reply and automatically switch back to input.
          playbackRecognition=false;
          playbackStatus();
          return;
        }
        if(err==="network"&&networkFailures++<2){
          show("Reconnecting","wait","Retrying speech recognition…");
          return resume(250*networkFailures);
        }
        const errors={
          "not-allowed":"Microphone access is off. Allow it or type instead.",
          "service-not-allowed":"Voice recognition isn't available in this browser.",
          "audio-capture":"Microphone unavailable. Close other audio apps and try again.",
          "network":"Voice connection lost. Check your connection and restart voice chat.",
          "language-not-supported":"English (India) voice input isn't supported on this device."
        };
        stop(errors[err]||"Voice recognition stopped. Tap the mic to restart.");
      };
      rec.onend=()=>{
        if(rec!==recognizer)return;
        recognizer=null;
        failures=!rec.hadResult&&performance.now()-started<900?failures+1:0;
        if(speech&&failures>=3){
          playbackRecognition=false;
          playbackStatus();
          return;
        }
        if(failures>=8)return stop("Your browser paused voice recognition. Tap the mic to resume.");
        resume(failures?Math.min(800,80*failures):0);
      };
      rec.start();
    }catch{
      pause();
      if(speech){
        playbackRecognition=false;
        playbackStatus();
      }else if(failures++<2)resume(120);
      else stop("Couldn't start the microphone. Check permissions or type instead.");
    }
  }
  function thinking(){
    pause();
    quiet();
    if(active){
      armIdle();
      show("Thinking","wait","Working on your request…");
    }
  }
  function reply(result){
    if(!result){
      if(active)stop("Connection interrupted. Check your cart and orders before trying again.");
      return;
    }
    checkout=["preview","voice_check","reconfirm"].includes(result.kind);
    pending=checkout?(result.kind==="reconfirm"||result.second||result.confirmation_step===2?
      'Final check: say “yes” or “confirm total”':'First check: say “yes” or “confirm order”'):"";
    if(!checkout&&result.suggestions?.length)pending="Try “"+result.suggestions[0]+"”";
    if(result.kind==="switch")pending='Say “replace cart”, “keep both carts” or “keep cart”';
    if(result.options?.length)pending="Say a dish name or number";
    if(result.restaurants?.length)pending="Say a restaurant name or number";
    if(active)armIdle();
    if(!speaker||!synth||document.hidden)return resume();
    pause();
    quiet();
    let line=result.text.replace(/₹([\d,]+)/g,"$1 rupees");
    if(result.kind==="switch")line=line.replace(/keep both carts/gi,"have separate baskets at both restaurants");
    if(result.options?.length){
      const names=result.options.slice(0,3).map((d,i)=>(i+1)+". "+d.name+", "+(d.price*result.portions)+" rupees.");
      const lead=result.kind==="over_budget"||result.kind==="unavailable"?
        result.text.split(" Nothing added")[0].replace(/₹([\d,]+)/g,"$1 rupees"):"Here are the choices.";
      line=lead+" "+names.join(" ")+" Which would you like?";
    }else if(result.restaurants?.length){
      line=result.restaurants.slice(0,3).map((r,i)=>(i+1)+". "+r.name+", "+r.eta_minutes+" minutes.").join(" ")+" Which menu would you like?";
    }
    if(checkout){
      const cart=result.cart||result.basket;
      // Do not synthesize the user's approval words into a listening mic.
      if(result.kind==="reconfirm"||result.second||result.confirmation_step===2){
        line="Final check. Total "+(result.total??cart?.total)+" rupees. Shall I submit it?";
      }else if(cart?.items?.length){
        line=cart.items.map(d=>d.quantity+" "+d.name).join(", ")+" from "+cart.restaurant.name+
          ". "+cart.total+" rupees"+(cart.address?", to "+cart.address+", "+cart.city:"")+". Is that correct?";
      }
    }else if(result.kind==="placed"){
      line="Your order has been placed. You can follow its delivery right here.";
    }
    const utterance=new SpeechSynthesisUtterance(line);
    speech=utterance;
    echoText=echoWords(line);
    utterance.lang="en-IN";
    utterance.rate=1.12;
    if(active)playbackStatus();
    function end(cancel=false){
      if(speech!==utterance)return;
      quiet(cancel);
      failures=0;
      resume();
    }
    utterance.onend=utterance.onerror=()=>end();
    speechTimer=setTimeout(()=>end(true),Math.min(45000,3000+line.length*95));
    try{
      synth.speak(utterance);
      if(speech===utterance&&active&&playbackRecognition)listen();
    }catch{utterance.onerror();}
  }
  mic.onclick=()=>{
    if(active)return stop("Voice chat ended.");
    if(!ready()||busy())return notify("Wait for Genie to finish, then tap the mic.");
    if(!Recognition)return notify("This browser doesn't support speech input. You can still type.");
    if(prompt.value.trim())return notify("Send or clear your draft before starting voice chat.");
    prompt.blur();
    quiet();
    if(!audioChosen)setSpeaker(true);
    active=true;
    playbackRecognition=true;
    failures=networkFailures=0;
    armIdle();
    show("Getting ready","wait");
    if(performance.now()<micReadyAt)resume();
    else listen();
  };
  audio.onclick=()=>{
    if(!synth)return notify("Read aloud isn't supported here.");
    audioChosen=true;
    setSpeaker(!speaker);
    if(!speaker&&speech){
      quiet();
      resume();
    }
  };
  prompt.addEventListener("focus",()=>{if(active)stop();});
  document.addEventListener("visibilitychange",()=>{if(document.hidden)stop();});
  window.addEventListener("pagehide",()=>stop());
  document.addEventListener("keydown",e=>{if(e.key==="Escape"&&active)stop();});
  window.addEventListener("offline",()=>{if(active)stop("Voice paused while offline. Reconnect and restart.");});
  show("","off");
  setSpeaker(false);
  return {stop,thinking,reply,clear:()=>stop()};
}
