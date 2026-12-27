"use strict";

// The server owns the conversation. This controller owns audio turn-taking.
// Interruptions are opt-in and disabled for checkout and sensitive changes.
// Only a new, final, command-like transcript can interrupt playback. Sound
// amplitude, interim captions, and empty recognition sessions never send a turn.
function createVoice({send, busy, notify, ready}) {
  const mic=document.querySelector("#mic"), prompt=document.querySelector("#prompt");
  const audio=document.querySelector("#audio"), bar=document.querySelector("#voice-bar");
  const status=document.querySelector("#voice-state"), hints=document.querySelector("#voice-hint");
  const Recognition=window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth=window.speechSynthesis;
  let active=false, speaker=false, audioChosen=false, recognizer=null, speech=null;
  let restart, idle, speechTimer, startTimer, started=0, failures=0, retries=0, drainChecks=0;
  let playbackRecognition=false, pending="", checkout=false, guarded=false, echoText="", micReadyAt=0;
  const outputTailMs=220, echoWindowMs=4500;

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
      if(tokens.length<2 || shortCommand.test(normalized))return false;
      if(tokens.length>=3 && (" "+said+" ").includes(" "+normalized+" ") &&
        (said.endsWith(normalized) || checkout) && !(tokens.length===3 && command.test(normalized)))return true;
      if(command.test(normalized))return false;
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
      playbackRecognition&&!guarded?"Speak a new command to interrupt":"Listening resumes after this reply");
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
    drainChecks=0;
    micReadyAt=performance.now()+outputTailMs;
    if(cancel)synth.cancel();
  }
  function pause(){
    clearTimeout(restart);
    clearTimeout(startTimer);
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
    checkout=guarded=false;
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
  function canListen(){
    return active && !busy() && !recognizer && (!speech || (playbackRecognition && !guarded));
  }
  function resume(delay=0){
    clearTimeout(restart);
    if(!canListen())return;
    if(document.hidden||document.querySelector("dialog[open]"))return stop();
    if(!speech)show("Getting ready","wait");
    restart=setTimeout(listen,speech?delay:Math.max(delay,micReadyAt-performance.now()));
  }
  function listen(){
    if(!canListen())return;
    if(document.hidden||document.querySelector("dialog[open]"))return stop();
    // Some speech engines fire "end" with audio still in the output queue.
    if(!speech && (synth?.speaking || synth?.pending)){
      if(++drainChecks>20)return stop("Audio is still playing. Tap the mic to restart.");
      micReadyAt=performance.now()+outputTailMs;
      return resume();
    }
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
        clearTimeout(startTimer);
        if(speech)playbackStatus();
        else show("Listening","listen");
      };
      rec.onresult=event=>{
        if(rec!==recognizer||!active||busy())return;
        clearTimeout(startTimer);
        const results=Array.from(event.results);
        const phrase=results.map(item=>item[0].transcript).join(" ").trim();
        const normalized=words(phrase);
        if(normalized)rec.hadResult=true;
        if(!normalized||filler.test(normalized)||/^[a-z]$/.test(normalized))return;
        const during=Boolean(speech);
        const final=results.every(item=>item.isFinal);
        const confidence=results[results.length-1]?.[0]?.confidence;
        const uncertain=typeof confidence==="number"&&confidence>0&&confidence<.6;
        // Never treat Genie's speech as a user instruction. For barge-in, a
        // distinct actionable final transcript is required, not just a sound.
        if((during||performance.now()<micReadyAt+echoWindowMs||echoWords(normalized)===echoText)&&isEcho(normalized)){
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
        if(!during && !uncertain && /^(enable|disable) (?:voice )?interruptions$/.test(normalized)){
          playbackRecognition=normalized.startsWith("enable");
          pause();armIdle();
          notify(playbackRecognition?"Interruptions on for this session. Use headphones to prevent echo.":"Interruptions off.");
          return resume();
        }
        if(uncertain && (guarded || /^(?:(?:genie|please|okay|yeah|ok) )?(?:clear|delete|empty|remove)\b/.test(normalized))){
          show("Listening","listen","I didn't catch that. Please repeat your request.");
          return;
        }
        pause();
        quiet();
        failures=retries=0;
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
        if(speech && ["audio-capture","network","aborted","no-speech"].includes(err)){
          playbackRecognition=false;
          playbackStatus();
          return;
        }
        if(err==="no-speech" && performance.now()-started>=900){
          failures=retries=0;
          return resume(100);
        }
        if(["network","audio-capture","aborted","no-speech"].includes(err) && retries<3){
          return resume(250*(++retries));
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
        clearTimeout(startTimer);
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
      // Recover if the recognition service never acknowledges start().
      startTimer=setTimeout(()=>{
        if(rec===recognizer)rec.onerror({error:"network"});
      },8000);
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
    const context=result.conversation;
    checkout=context?["review","final"].includes(context.state):
      ["preview","voice_check","reconfirm"].includes(result.kind);
    guarded=checkout || ["move","city","clear_confirm"].includes(context?.state);
    pending=context?.hint || (result.suggestions?.length?"Try “"+result.suggestions[0]+"”":"");
    if(active)armIdle();
    if(!speaker||!synth||document.hidden||typeof SpeechSynthesisUtterance==="undefined")return resume();
    pause();
    quiet();
    let line=result.text.replace(/₹([\d,]+)/g,"$1 rupees");
    if(result.kind==="switch")line=line.replace(/keep both carts/gi,"have separate baskets at both restaurants");
    if(result.surprise && result.options?.length===1){
      const pick=result.options[0];
      line="Another pick is "+pick.name+" from "+pick.restaurant+" for "+
        (pick.price*result.portions)+" rupees. Your cart is unchanged. Would you like to choose it?";
    }else if(result.options?.length){
      const names=result.options.map((d,i)=>(i+1)+". "+d.name+", "+(d.price*result.portions)+" rupees.");
      const lead=result.kind==="over_budget"||result.kind==="unavailable"?
        result.text.split(" Nothing added")[0].replace(/₹([\d,]+)/g,"$1 rupees"):"Here are the choices.";
      line=lead+" "+names.join(" ")+" Which would you like?";
    }else if(result.restaurants?.length){
      line=result.restaurants.slice(0,3).map((r,i)=>(i+1)+". "+r.name+", "+r.eta_minutes+" minutes.").join(" ")+" Which menu would you like?";
    }
    if(context?.state==="clear_confirm"){
      line="Should I empty your food cart?";
    }
    if(context?.state==="move"){
      // Never play back the exact destructive command over the speaker.
      line=line.split("Say “")[0]+" Use the choices on screen or say the switch command shown there.";
    }
    if(checkout){
      const cart=result.cart||result.basket;
      // Do not synthesize the user's approval words into a listening mic.
      if(context?.state==="final"||result.kind==="reconfirm"||result.second||result.confirmation_step===2){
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
      if(speech===utterance&&canListen())listen();
    }catch{end(true);}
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
    playbackRecognition=false;
    failures=retries=0;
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
