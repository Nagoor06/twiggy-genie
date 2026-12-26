"use strict";

// One recognizer per utterance. Several phone browsers end their own session
// after the first sentence, even when a continuous session was requested.
function createVoice({send, busy, notify, ready}) {
  const mic = document.querySelector("#mic");
  const prompt = document.querySelector("#prompt");
  const audio = document.querySelector("#audio");
  const bar = document.querySelector("#voice-bar");
  const status = document.querySelector("#voice-state");
  const hints = document.querySelector("#voice-hint");
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth = window.speechSynthesis;
  let active = false, speaker = false, audioChosen = false, recognizer, speech;
  let idle, restart, speechTimer, emptyTurns = 0, lastStarted = 0;
  let pending = "";
  const interrupt = document.querySelector("#interrupt");
  let context, meterStream, frame;

  // Detect close speech locally during playback. Never feed synthesizer audio
  // into a recognizer or use a volume threshold as a checkout instruction.
  function releaseMeter(){
    cancelAnimationFrame(frame);
    meterStream?.getTracks().forEach(track=>track.stop());
    meterStream=null;
  }
  function prepareMeter(){
    const Audio = window.AudioContext || window.webkitAudioContext;
    if(!Audio || !navigator.mediaDevices?.getUserMedia || context)return;
    try{
      context = new Audio();
      context.resume().catch(()=>{});
    }catch{ /* The interrupt button works without Web Audio. */ }
  }
  function cutIn(){
    if(!speech)return;
    quiet();
    if(!active || busy())return;
    armIdle();
    show("Getting ready","wait");
    listen();
  }
  interrupt.onclick=cutIn;
  async function monitor(utterance){
    if(!context||context.state!=="running")return;
    try {
      const stream=await navigator.mediaDevices.getUserMedia({audio:{
        echoCancellation:true,noiseSuppression:true,autoGainControl:false
      }});
      if(!active||speech!==utterance||!context){
        stream.getTracks().forEach(track=>track.stop());
        return;
      }
      meterStream=stream;
      const analyser=context.createAnalyser();
      analyser.fftSize=1024;
      context.createMediaStreamSource(stream).connect(analyser);
      const samples=new Float32Array(analyser.fftSize);
      let noise=0.005, started=performance.now(), onset=null;
      hints.textContent="Speak to interrupt";
      function sample(now){
        if(!active||speech!==utterance||meterStream!==stream)return;
        analyser.getFloatTimeDomainData(samples);
        let power=0;
        for(const v of samples)power+=v*v;
        const level=Math.sqrt(power/samples.length);
        if(now-started>140 && level>Math.max(.025,noise*3.4)){
          onset ??= now;
          if(now-onset>=65)return cutIn();
        }else{
          onset=null;
          noise=.91*noise+.09*level;
        }
        frame=requestAnimationFrame(sample);
      }
      frame=requestAnimationFrame(sample);
    }catch{
      if(speech===utterance)releaseMeter();
    }
  }

  function show(label, state, text = "") {
    bar.hidden = !active;
    interrupt.hidden = !active || state!=="speak";
    document.querySelector("#talk-now span").textContent = active ? "End voice" : "Talk to Genie";
    bar.dataset.state = state;
    status.textContent = label;
    hints.textContent = text || (state === "listen" ? pending || "Say “stop listening” to end" : "");
    mic.classList.toggle("listening", active);
    mic.setAttribute("aria-pressed", String(active));
    mic.title = active && state==="speak" ? "Interrupt Genie" : active ? "Stop listening" : "Start hands-free voice chat";
    mic.setAttribute("aria-label", mic.title);
  }
  function setSpeaker(on) {
    speaker = Boolean(on && synth);
    audio.setAttribute("aria-pressed", String(speaker));
    audio.querySelector("span").textContent = speaker ? "Read aloud on" : "Read aloud off";
  }
  function quiet() {
    clearTimeout(speechTimer);
    releaseMeter();
    if (!speech) return;
    speech.onend = speech.onerror = null;
    speech = null;
    synth.cancel();
  }
  function pause() {
    clearTimeout(restart);
    const old = recognizer;
    recognizer = null;
    if (old) {
      old.onresult = old.onstart = old.onend = old.onerror = null;
      try { old.abort(); } catch { /* Already stopped by the browser. */ }
    }
  }
  function stop(reason) {
    active = false;
    pause();
    quiet();
    context?.close().catch(()=>{});
    context=null;
    clearTimeout(idle);
    if (!audioChosen) setSpeaker(false);
    show("", "off");
    if (reason) notify(reason);
  }
  function armIdle() {
    clearTimeout(idle);
    idle = setTimeout(() => stop("Voice stopped after 90 seconds of inactivity."), 90000);
  }
  function resume(delay = 75) {
    clearTimeout(restart);
    if (!active || busy() || speech || recognizer) return;
    if (document.hidden || document.querySelector("dialog[open]")) return stop();
    show("Getting ready", "wait");
    restart = setTimeout(listen, delay);
  }
  function listen() {
    if (!active || speech || busy() || recognizer) return;
    if (document.hidden || document.querySelector("dialog[open]")) return stop();
    let rec;
    try {
      rec = new Recognition();
      rec.lang = "en-IN";
      rec.continuous = false;
      rec.interimResults = true;
      recognizer = rec;
      lastStarted = Date.now();
      rec.onstart = () => {if (rec === recognizer) show("Listening", "listen");};
      rec.onresult = event => {
        if (rec !== recognizer || !active || busy() || speech) return;
        const results = Array.from(event.results);
        const phrase = results.map(item => item[0].transcript).join(" ").trim();
        if (!phrase) return;
        armIdle();
        if (!results.every(item => item.isFinal)) {
          show("Listening", "listen", phrase);
          return;
        }
        pause();
        emptyTurns = 0;
        if (/^(stop listening|stop voice|turn (?:the )?mic off|end voice chat)[.!?]*$/i.test(phrase)) {
          stop("Voice chat ended.");
          return;
        }
        if (phrase.length > prompt.maxLength) return stop("Try a shorter request.");
        send(phrase, true);
      };
      rec.onerror = event => {
        if (rec !== recognizer || !active) return;
        if (event.error === "no-speech") {
          pause();
          resume(180);
          return;
        }
        const errors = {
          "not-allowed": "Microphone access is off. Allow it in your browser settings or type instead.",
          "service-not-allowed": "Voice recognition is unavailable in this browser.",
          "audio-capture": "Microphone unavailable. Close other audio apps and try again.",
          "network": "Voice connection lost. Check your network and tap the mic to retry.",
          "language-not-supported": "English (India) voice input isn’t supported on this device."
        };
        stop(errors[event.error] || "Voice session interrupted. Tap the mic to restart.");
      };
      rec.onend = () => {
        if (rec !== recognizer) return;
        recognizer = null;
        emptyTurns = Date.now() - lastStarted < 1250 ? emptyTurns + 1 : 0;
        if (emptyTurns >= 4) return stop("Your browser paused the mic. Tap it to resume.");
        resume(120 + 240 * emptyTurns);
      };
      rec.start();
    } catch {
      stop("Couldn’t start the microphone. Check permissions or type instead.");
    }
  }
  function thinking() {
    pause();
    quiet();
    if (active) {
      armIdle();
      show("Thinking", "wait", "Working on your request…");
    }
  }
  function reply(result) {
    if (!result) {
      if (active) stop("Voice paused. Check your cart before retrying.");
      return;
    }
    const confirmation = ["preview", "voice_check", "reconfirm"].includes(result.kind);
    const phrase = result.kind === "reconfirm" || result.second ? "confirm total" : "confirm order";
    pending = confirmation ? 'Say “' + phrase + '” or “not now”' : "";
    if (result.suggestions?.length) pending = "Try “" + result.suggestions[0] + "”";
    if (result.kind === "switch") pending = "Say “replace cart” or “keep cart”";
    if (result.options?.length) pending = "Say a dish name or number";
    if (result.restaurants?.length) pending = "Say a restaurant name or number";
    if (active) armIdle();
    if (!speaker || !synth || document.hidden) return resume();
    quiet();
    let line = result.text.replaceAll("₹", "rupees ");
    if (result.options?.length) {
      const names=result.options.map((d,i)=>(i+1)+". "+d.name+", "+(d.price*result.portions)+" rupees.");
      const lead = result.text.split(" Choose by")[0];
      line=lead+" "+names.join(" ")+(result.more?" Choose a number or say more options.":" Choose by name or number.");
    } else if (result.restaurants?.length) {
      line=result.restaurants.slice(0,3).map((r,i)=>(i+1)+". "+r.name+", "+r.eta_minutes+" minutes.").join(" ")+" Which menu should I open?";
    }
    if (confirmation) {
      // The actual confirmation words are displayed, never read into an open mic.
      line = result.kind==="voice_check" ? "Please use the confirmation shown on screen." :
        result.kind==="reconfirm" ? "This order needs a second confirmation. Check the total on screen." :
        result.cart ? result.cart.items.map(d=>d.quantity+" "+d.name).join(", ")+
          " from "+result.cart.restaurant.name+", "+result.cart.total+" rupees. Shall I place it?" : line;
    }
    const utterance = new SpeechSynthesisUtterance(line);
    speech = utterance;
    utterance.lang = "en-IN";
    utterance.rate=1.08;
    if (active) show("Speaking", "speak", "Tap to speak now");
    function end() {
      if (speech !== utterance) return;
      speech = null;
      clearTimeout(speechTimer);
      releaseMeter();
      resume(90);
    }
    utterance.onend = end;
    utterance.onerror = () => {
      if (speech !== utterance) return;
      setSpeaker(false);
      notify("Read aloud unavailable. You can still use the mic.");
      end();
    };
    speechTimer = setTimeout(() => {
      quiet();
      resume(120);
    }, Math.min(60000, 5500 + line.length * 110));
    try { synth.speak(utterance); if(active)monitor(utterance); } catch { utterance.onerror(); }
  }
  mic.onclick = () => {
    if (active && speech) return cutIn();
    if (active) return stop("Voice chat ended.");
    if (!ready() || busy()) return notify("Wait for Genie to finish, then tap the mic.");
    if (!Recognition) return notify("This browser doesn’t support speech input. You can still type.");
    if (prompt.value.trim()) return notify("Send or clear your draft before starting voice chat.");
    prompt.blur();
    quiet();
    if (!audioChosen) setSpeaker(true);
    active = true;
    if(speaker)prepareMeter();
    emptyTurns = 0;
    armIdle();
    // Keep the first start inside the user's tap. Subsequent starts follow playback.
    show("Getting ready", "wait");
    listen();
  };
  audio.onclick = () => {
    if (!synth) return notify("Read aloud isn’t supported here.");
    audioChosen = true;
    setSpeaker(!speaker);
    if (!speaker) { quiet(); resume(); } else if(active)prepareMeter();
  };
  prompt.addEventListener("focus", () => { if (active) stop(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); });
  window.addEventListener("pagehide", () => stop());
  document.addEventListener("keydown", e => { if (e.key === "Escape" && active) stop(); });
  show("", "off");
  setSpeaker(false);
  return {stop, thinking, reply, clear: () => { pending = ""; stop(); }};
}
