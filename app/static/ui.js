"use strict";
const $ = selector => document.querySelector(selector);
const paths = {
  home:"M3 11 12 3l9 8v10h-6v-7H9v7H3Z",
  store:"M3 10 5 4h14l2 6q-2 5-6 1-3 4-6 0-4 4-6-1Zm2 3v8h14v-8m-9 8v-5h4v5",
  sparkles: "M9 5Q10 14 18 14Q10 15 9 23Q8 15 1 14Q8 14 9 5ZM18 1Q18 6 23 6Q18 7 18 12Q17 7 13 6Q17 6 18 1Z",
  pin: "M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0ZM15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  down:"m6 9 6 6 6-6", up:"M12 20V4m-7 7 7-7 7 7", arrow:"M5 19 19 5M6 5h13v13",
  plusbox:"M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM12 8v8M8 12h8",
  clock:"M3 5v5h5M3 10a9 9 0 1 1 1 7M12 7v5l4 2",
  user:"M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21c0-9 16-9 16 0",
  bag:"M5 7h14l2 13q0 2-2 2H5q-2 0-2-2ZM8 10V6a4 4 0 0 1 8 0v4",
  mic:"M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0ZM5 10v2a7 7 0 0 0 14 0v-2M12 19v3",
  shield:"M12 2Q8 5 4 5v7q0 6 8 10 8-4 8-10V5q-4 0-8-3Zm-4 10 3 3 5-6",
  sound:"M4 9h4l5-5v16l-5-5H4ZM17 9q3 3 0 6m3-9q5 6 0 12",
  edit:"m4 15 12-12q1-1 2 0l3 3q1 1 0 2L9 20l-6 1Zm10-10 5 5",
  leaf:"M20 3Q18 5 11 5a8 8 0 1 0 8 11q3-5 1-13ZM3 22q5-7 12-12",
  filter:"M3 6h8m4 0h6M3 18h3m4 0h11M15 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0ZM10 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z",
  wallet:"M19 8V4q0-2-2-1L5 6Q3 6 3 9v10q0 2 2 2h14q2 0 2-2V9q0-1-2-1H4m17 4h-6v5h6",
  x:"M6 6l12 12M18 6 6 18"
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
  const path = document.createElementNS(svg.namespaceURI,"path");
  path.setAttribute("d",paths[name]);
  for (const [key, value] of Object.entries({viewBox:"0 0 24 24", class:"icon", "aria-hidden":"true",
    stroke:"currentColor", "stroke-width":1.85, "stroke-linecap":"round", "stroke-linejoin":"round",
    fill:name==="sparkles"?"currentColor":"none"})) svg.setAttribute(key,value);
  svg.append(path);
  return svg;
}
document.querySelectorAll("[data-icon]").forEach(el=>el.replaceWith(icon(el.dataset.icon)));
function node(tag, text, css) {
  const el=document.createElement(tag);
  if (text!==undefined) el.textContent=text;
  if (css) el.className=css;
  return el;
}
function button(text, click, css) {
  const el=node("button",text,css);
  el.type="button";
  el.onclick=()=>Promise.resolve().then(click).catch(notify);
  return el;
}
function row(left,right,css=""){
  const el=node("div",undefined,"row "+css);
  el.append(node("span",left),node("b",right));
  return el;
}
let data, cart, busy=false, timer;
const voice = createVoice({send, busy:()=>busy, notify, ready:()=>Boolean(data && cart)});
$("#stop-voice").onclick = () => voice.stop();
const smallScreen = matchMedia("(max-width: 880px)");
const sheet = $("#cart-sheet");
const viewport = window.visualViewport;
const discover = createDiscovery();
function fitScreen() {
  if (!viewport || Math.abs(viewport.scale - 1) > .02) return;
  const root = document.documentElement;
  root.style.setProperty("--app-height", viewport.height + "px");
  root.style.setProperty("--app-top", viewport.offsetTop + "px");
  document.body.classList.toggle("compact", viewport.height < 490 && smallScreen.matches);
}
if (viewport) {
  viewport.addEventListener("resize", fitScreen);
  viewport.addEventListener("scroll", fitScreen);
}
fitScreen();
const watchers=new Map();
const money=value=>"₹"+value.toLocaleString("en-IN");
const pretty=s=>s[0].toUpperCase()+s.slice(1).toLowerCase().replaceAll("_"," ");
const modal=el=>{ voice.stop(); document.querySelector("dialog[open]")?.close(); el.showModal(); };
document.querySelectorAll("dialog:not(#cart-sheet)").forEach(el=>{
  const close=button("",()=>el.close(),"close");
  close.append(icon("x"));
  close.ariaLabel="Close";
  el.prepend(close);
});
function notify(err) {
  const toast=$("#toast");
  (document.querySelector("dialog[open]")||document.body).append(toast);
  toast.textContent=err.message||String(err);
  toast.hidden=false;
  clearTimeout(timer);
  timer=setTimeout(()=>toast.hidden=true,5000);
}
async function api(path, body, method) {
  const res=await fetch("/api/"+path,{method:method||(body?"POST":"GET"),
    headers:body?{"Content-Type":"application/json"}:{},body:body?JSON.stringify(body):undefined});
  const payload=await res.json();
  if (!res.ok) throw Object.assign(new Error(payload.detail||"Please try again."),{status:res.status});
  return payload;
}
function profile() {
  const p=data.profile;
  $("#city").textContent=p.city;
  $("#diet").textContent={veg:"Vegetarian",nonveg:"Non-vegetarian",jain:"Jain",eggetarian:"Eggetarian"}[p.diet];
  $("#allergies").textContent=p.allergens.map(pretty).join(", ")||"None set";
  $("#budget").textContent=money(p.budget);
  $("#connected").textContent="Ready to order";
  $("#mobile-city").textContent=p.city;
  $("#mobile-diet").textContent=$("#diet").textContent;
  $("#mobile-budget").textContent=money(p.budget);
  $(".mobile-prefs").setAttribute("aria-label", "Change preferences, " + p.city + ", " + $("#diet").textContent + ", " + money(p.budget));
}
function controls(d){
  const step=node("div",undefined,"step");
  const change=async by=>{
    if(busy)return;
    await api("cart",{mode:"set",dish_id:d.id,quantity:d.quantity+by,expected_revision:cart.revision});
    disableActions();
    await refresh();
  };
  const less=button("−",()=>change(-1)), more=button("+",()=>change(1));
  less.ariaLabel="Decrease "+d.name;
  more.ariaLabel="Increase "+d.name;
  step.append(less,node("b",d.quantity),more);
  return step;
}
function renderCart(c) {
  cart=c;
  const count=c.items.reduce((n,d)=>n+d.quantity,0);
  const badge=$("#count");
  const changed=Number(badge.textContent)!==count;
  badge.textContent=count;
  badge.hidden=!count;
  if(changed && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    badge.animate?.([{transform:"scale(.75)"},{transform:"scale(1.25)"},{transform:"scale(1)"}],{duration:300});
  }
  $("#cart-peek").hidden=!count;
  $("#cart-peek span").textContent=count+(count===1?" item":" items")+" · "+money(c.total);
  $("#total-items").textContent=count+" item"+(count===1?"":"s");
  $("#empty").hidden=count>0;
  $("#browse-empty").hidden=count>0;
  const box=$("#basket");
  box.hidden=!count;
  box.replaceChildren();
  if (!count)return;
  box.append(node("h3",c.restaurant.name),node("p",c.eta_minutes+" min · "+c.city));
  c.items.forEach(d=>{
    const line=node("div",undefined,"line");
    line.append(node("b",d.name),node("small",money(d.price)+" each · Spice "+d.spice_level+"/5"));
    const flex=node("div",undefined,"row");
    flex.append(controls(d),node("b",money(d.subtotal)));
    line.append(flex);
    box.append(line);
  });
  box.append(row("Total",money(c.total),"sum"),node("p","Deliver to "+c.address),
    button("Review order",()=>send("Preview order"),"primary"),
    button("Clear cart",()=>send("Clear cart"),"secondary"));
}
async function refresh(){renderCart(await api("cart"));}
async function boot(){
  try {data=await api("profile");}
  catch(err){
    if(err.status!==401)throw err;
    await api("auth/guest",{});
    data=await api("profile");
  }
  await refresh();
  profile();
  discover.load();
  for(const order of await api("orders")){
    if(!["CANCELLED","DELIVERED"].includes(order.status))watch(order);
  }
}
function openCart() {
  if (!smallScreen.matches || sheet.open) return;
  sheet.append($("#side"));
  modal(sheet);
}
$("#mobile-cart").onclick=$("#cart-peek").onclick=openCart;
$("#close-cart").onclick=()=>sheet.close();
sheet.onclose=()=>{ if(!sheet.open) $("main").append($("#side")); };
sheet.onclick=e=>{ if (e.target===sheet) sheet.close(); };
smallScreen.addEventListener("change",()=>{ if(!smallScreen.matches) sheet.close(); });
document.querySelectorAll("[data-edit]").forEach(el=>el.onclick=()=>{
  if(!data) return notify("Still connecting. Try again shortly.");
  const form=$("#settings"), p=data.profile;
  form.elements.city.replaceChildren(...data.cities.map(city=>new Option(city,city)));
  for (const key of ["city","address","budget","lat","lng","diet"])form.elements[key].value=p[key]??"";
  form.elements.city.onchange=()=>{
    form.elements.lat.value=form.elements.lng.value="";
    form.elements.address.value="City centre";
  };
  $("#checks").replaceChildren(...data.known_allergens.map(a=>{
    const label=node("label"), input=node("input");
    input.type="checkbox"; input.name="allergens"; input.value=a;
    input.checked=p.allergens.includes(a);
    label.append(input,pretty(a));
    return label;
  }));
  modal($("#profile"));
});
$("#settings").onsubmit=async e=>{
  e.preventDefault();
  const f=new FormData(e.target);
  const body=Object.fromEntries(f);
  body.allergens=f.getAll("allergens");
  for(const k of ["budget","lat","lng"])body[k]=body[k]===""?null:Number(body[k]);
  try {
    data=await api("profile",body,"PUT");
    $("#profile").close();
    profile(); disableActions(); voice.clear(); await refresh(); discover.load();
    notify("Preferences saved");
  } catch(err){notify(err);}
};
$("#account").onclick=()=>{
  if(!data)return notify("Still connecting. Try again shortly.");
  $("#identity").textContent=data.email||"You’re ordering as a guest. Sign in to load your saved profile, or create an account to save these preferences. Guest orders stay separate.";
  $("#auth").hidden=!!data.email; $("#logout").hidden=!data.email;
  modal($("#login"));
};
$("#auth").onsubmit=async e=>{
  e.preventDefault();
  const body=Object.fromEntries(new FormData(e.target)), action=e.submitter.value;
  if(action==="signup")body.profile=data.profile;
  try{await api("auth/"+action,body);location.reload();}catch(err){notify(err);}
};
$("#logout").onclick=async()=>{await api("auth/logout",{});location.reload();};
$("#history").onclick=async()=>{
  voice.stop();
  const box=$("#order-list");
  box.replaceChildren();
  try{
    const history=await api("orders");
    if(!history.length)box.append(node("p","Your placed orders will appear here."));
    for(const order of history){
      const line=node("div",undefined,"order");
      line.append(row(order.restaurant.name,money(order.total)),node("p",order.order_id+" · "+pretty(order.status)),
        node("p",order.items.map(d=>d.quantity+" × "+d.name).join(", ")));
      if(["PLACED","ACCEPTED"].includes(order.status)){
        line.append(button("Cancel order",()=>{$("#orders").close();send("Cancel order "+order.order_id);},"secondary"));
      }
      box.append(line);
    }
    modal($("#orders"));
  }catch(err){notify(err);}
};
function scrollEnd(){
  if(!discover.isChat())return;
  const tl=$("#timeline"), last=$("#messages").lastElementChild;
  tl.scrollTop=tl.scrollHeight;
  if(last && last.offsetHeight>tl.clientHeight-16){
    const gap=last.getBoundingClientRect().top-tl.getBoundingClientRect().top;
    if(gap<0)tl.scrollTop+=gap-8;
  }
}
function watch(order) {
  if(watchers.has(order.order_id))return;
  discover.navigate("talk");
  const badge=node("div","Tracking "+order.order_id+"…","live");
  $("#messages").append(badge);
  const s=new EventSource("/api/orders/"+order.order_id+"/events");
  watchers.set(order.order_id,s);
  s.onerror=()=>{if(s.readyState===EventSource.CLOSED) {
    watchers.delete(order.order_id);
    badge.textContent="Tracking paused. Open Orders to check the latest status.";
  }};
  s.addEventListener("status",event=>{
    const update=JSON.parse(event.data);
    const stages=["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"];
    const meter=node("div",undefined,"journey");
    const progress=stages.indexOf(update.status);
    stages.forEach((stage,i)=>meter.append(node("i",undefined,i<=progress?"reached":"")));
    badge.replaceChildren(row(pretty(update.status),money(update.total)),node("small",update.restaurant.name+" · "+update.order_id));
    if(progress>=0)badge.append(meter);
    badge.dataset.status=update.status;
    if(["DELIVERED","CANCELLED"].includes(update.status)){
      s.close();watchers.delete(update.order_id);
    }
    scrollEnd();
  });
}
function disableActions(){
  document.querySelectorAll(".actions button,.option").forEach(el=>el.disabled=true);
}
function foodType(d) {
  return {veg:"Veg",egg:"Egg",nonveg:"Non-veg"}[d.veg_type];
}
function illustration(dish) {
  const label=dish.cuisine || dish.name;
  const kind=/dessert|sweet|cake|ice cream|gulab|brownie|kheer|barfi|jalebi|chikki|rasgulla/i.test(label)?"sweet":
    /dosa|south indian|idli|vada|uttapam/i.test(label)?"dosa":
    /biryani|rice|pulao|khichdi/i.test(label)?"rice":
    /north indian|curry|butter|paneer|rogan|chicken|dal|seafood/i.test(label)?"curry":
    /healthy|salad|bowl|sprout|light/i.test(label)?"light":"spicy";
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  const use=document.createElementNS(svg.namespaceURI,"use");
  svg.setAttribute("aria-hidden","true");
  svg.setAttribute("class","dish-art "+kind);
  use.setAttribute("href","/static/food.svg?v=3#"+kind);
  svg.append(use);
  return svg;
}
function receipt(cart) {
  const card=node("section",undefined,"receipt");
  const heading=node("div",undefined,"dish-title");
  const detail=node("div");
  detail.append(node("b",cart.restaurant.name),node("small",cart.eta_minutes+" min · "+cart.city));
  heading.append(illustration(cart.items[0]),detail);
  card.append(heading);
  for(const item of cart.items)card.append(row(item.quantity+" × "+item.name,money(item.subtotal)));
  card.append(row("Total",money(cart.total),"receipt-total"));
  const meter=node("progress");
  meter.max=cart.budget;meter.value=cart.total;
  meter.setAttribute("aria-label","Budget used");
  card.append(meter,node("small",money(cart.budget-cart.total)+" left in your "+money(cart.budget)+" budget"));
  return card;
}
function finish(answer, data) {
  if(data.kind==="preview" && data.cart?.items?.length) {
    const line=answer.querySelector(".reply-text");
    const first=data.cart.items[0];
    const lead=data.text.split(first.quantity+" × "+first.name)[0];
    line.textContent=lead.trim().replace(/ is$/,"") || "Here’s your order";
    answer.append(receipt(data.cart));
    answer.append(node("p","Deliver to "+data.cart.address+". "+(data.cart.total>2000?"This total needs two confirmations. ":"")+"Shall I place it?","ask"));
  }
  const actions=node("div",undefined,"actions");
  const offer=(text,prompt=text)=>actions.append(button(text,()=>send(prompt)));
  if(data.suggestions?.length){
    for(const choice of data.suggestions){
      if(choice==="Edit preferences") actions.append(button(choice,()=>$(".mobile-prefs").click()));
      else offer(choice);
    }
  } else if(["preview","reconfirm","voice_check"].includes(data.kind)){
    offer(data.kind==="reconfirm"||data.second?"Yes, confirm total":"Yes, place order","Yes");
    offer("Not now","No");
  } else if(data.kind==="profile"){
    const info=node("div",undefined,"saved");
    info.append(icon("leaf"),node("strong",data.settings.diet),node("span",data.settings.city+" · "+money(data.settings.budget)));
    answer.append(info);
    offer("Show options","Show me the options");
    actions.append(button("Edit preferences",()=>$(".mobile-prefs").click()));
  } else if(data.kind==="switch"){
    offer("Replace cart");offer("Keep cart");
  } else if(data.kind==="profile_conflict"){
    offer("Review cart","Review order");offer("Clear cart");
    actions.append(button("Edit preferences",()=>$(".mobile-prefs").click()));
  } else if(data.kind==="diet_prompt" || data.kind==="no_options"){
    actions.append(button("Edit preferences",()=>$(".mobile-prefs").click()),button("New chat",()=>$("#new").click()));
  } else if(data.kind==="restaurants"){
    const shops=node("div",undefined,"places");
    shops.append(...data.restaurants.slice(0,3).map(discover.card));
    answer.append(shops);
    actions.append(button("All restaurants",discover.openList));
  } else if(data.kind==="kept" || data.kind==="declined" || data.kind==="blocked"){
    if(cart.items.length)offer("Review cart","Review order");
    offer("Show options","Show me options");
    actions.append(button("Restaurants",discover.openList));
  } else if(["refuse","unavailable","clarify","cart","over_budget"].includes(data.kind)){
    offer("Show options","Show me options");actions.append(button("Restaurants",discover.openList));
  }
  if(data.options){
    const grid=node("div",undefined,"picks");
    for(const [i,dish] of data.options.entries()){
      const option=button("",()=>send("Add "+dish.id,false,"Choose "+dish.name),"option");
      const detail=node("span",dish.name);
      detail.append(node("small",dish.restaurant),node("small",foodType(dish)+" · "+dish.eta_minutes+" min · ★ "+dish.rating));
      const price=money(dish.price*data.portions);
      option.append(node("i",String(i+1),"ordinal"),illustration(dish),detail,node("b",(data.portions>1?data.portions+" × · ":"")+price+" →"));
      grid.append(option);
    }
    answer.append(grid);
    if(data.more)offer("More options");
    offer("Cheapest first");offer("Fastest first");
  }
  if(actions.childElementCount)answer.append(actions);
  if(data.kind==="placed")watch(data.order);
}

async function send(raw, fromVoice=false, visibleText=""){
  const message=raw.trim();
  if(!message)return;
  if(busy)return notify("Genie is finishing the last request.");
  if(!data||!cart)return notify("Still connecting. Try again shortly.");
  busy=true;
  voice.thinking();
  $("#send").disabled=true;
  sheet.close();
  discover.navigate("talk");
  disableActions();
  const input=$("#prompt");
  if(!fromVoice && smallScreen.matches && document.activeElement instanceof HTMLInputElement)document.activeElement.blur();
  if(!fromVoice && smallScreen.matches)input.blur();
  input.value="";input.rows=1;
  const messages=$("#messages"), reply=node("div",undefined,"reply"), img=node("img");
  img.src="/static/genie.svg";img.alt="";
  const answer=node("div",undefined,"answer"), steps=node("details",undefined,"steps");
  const title=node("summary","How Genie helped"), output=node("p","","reply-text");
  const progress=node("div","Thinking","thinking");
  steps.append(title);
  answer.append(node("b","Genie"),progress,output);
  reply.append(img,answer);
  const bubble=node("div",visibleText||message,"bubble");
  if (fromVoice)bubble.prepend(icon("mic"));
  messages.append(bubble,reply);
  scrollEnd();
  let result;
  try{
    const response=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({message,voice:fromVoice})});
    if(!response.ok)throw new Error(response.status===401?"Session expired. Refresh to start again.":"Couldn’t send that request. Try again.");
    const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer="";
    while(true){
      const {value,done}=await reader.read();
      if(done)break;
      buffer+=value;
      const chunks=buffer.split("\n\n");buffer=chunks.pop();
      for(const event of chunks){
        const [header, content]=event.split("\n"), type=header.slice(7), payload=JSON.parse(content.slice(6));
        if(type==="progress")progress.textContent=payload.label;
        else if(type==="step"){
          const line=node("div",payload.label);
          line.append(node("small",payload.summary));
          steps.append(line);
        }else if(type==="delta"){
          progress.hidden=true;
          output.textContent+=payload.text;
        }else if(type==="done"){
          progress.hidden=true;
          output.textContent=payload.text;
          finish(answer,payload);
          // The cart refresh is part of this turn. Do not offer taps we would ignore.
          answer.querySelectorAll("button").forEach(el=>el.disabled=true);
          if(steps.childElementCount>1)answer.append(steps);
          result=payload;
        }else if(type==="error")throw new Error(payload.detail);
        scrollEnd();
      }
    }
    if(!result)throw new Error("Stream ended early. Check your orders before retrying.");
  }catch(err){
    progress.hidden=true;
    output.textContent=err instanceof TypeError?"Connection interrupted. Check Orders before retrying.":err.message;
    if(!result && err.message.startsWith("Session expired"))
      answer.append(button("Refresh",()=>location.reload(),"secondary"));
  }finally{
    if(result?.kind==="profile"){
      try{data=await api("profile");profile();discover.load();}catch(e){notify(e);}
    }
    await refresh().catch(notify);
    busy=false;
    answer.querySelectorAll("button").forEach(el=>el.disabled=false);
    $("#send").disabled=false;
    scrollEnd();
    voice.reply(result);
  }
}
$("#composer").onsubmit=e=>{e.preventDefault();send($("#prompt").value);};
$("#prompt").onkeydown=e=>{
  if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();$("#composer").requestSubmit();}
};
$("#prompt").oninput=e=>{
  e.target.rows=1;
  e.target.rows=Math.min(5,Math.ceil((e.target.scrollHeight-8)/24));
};
document.querySelectorAll("[data-send]").forEach(el=>el.onclick=()=>send(el.dataset.send));
$("#new").onclick=async()=>{
  if(busy)return;
  voice.clear();
  try{
    await api("chat/reset",{});
    $("#messages").replaceChildren();discover.navigate("home");
    for(const watcher of watchers.values())watcher.close();
    watchers.clear();
    $("#timeline").scrollTop=0;
    if(!smallScreen.matches)$("#prompt").focus();
  }catch(err){notify(err);}
};
window.addEventListener("focus",()=>{if(data&&!busy)refresh().catch(notify);});
boot().catch(()=>{ $("#connected").textContent="Offline"; notify("Couldn’t connect to Genie. Refresh to retry."); });
