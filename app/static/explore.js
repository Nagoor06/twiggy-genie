"use strict";
// Browser navigation is independent of the chat history and active cart.
function createDiscovery() {
  const tabs = document.querySelectorAll("[data-page]");
  const find = $("#find"), sort = $("#sort");
  let restaurants = [], cuisine = "", view = "home", listY = 0, generation = 0, menuRequest = 0;
  const nameFor = {home:"#welcome",places:"#explore",talk:"#messages"};

  function navigate(next) {
    view = next;
    for (const [key, selector] of Object.entries(nameFor)) $(selector).hidden = key !== next;
    for (const btn of tabs) btn.setAttribute("aria-pressed",String(btn.dataset.page===next));
    $("#timeline").scrollTop=next==="talk" ? $("#timeline").scrollHeight : 0;
  }
  function list() {
    menuRequest++;
    $("#menu-view").hidden=true;
    $("#directory").hidden=false;
    navigate("places");
  }
  function openList() {
    sheet.close();
    list();
    resetFilters();
  }
  for (const btn of tabs) btn.onclick=()=>{
    if(btn.dataset.page==="places")return openList();
    if(btn.dataset.page==="talk" && !$("#messages").childElementCount)return send("Show me options");
    navigate(btn.dataset.page);
  };
  $("#see-all").onclick=$("#browse-empty").onclick=openList;
  $("#talk-now").onclick=()=>$("#mic").click();
  $("#back").onclick=()=>{list();$("#timeline").scrollTop=listY;};

  function card(r) {
    const tile=button("",()=>menu(r),"place");
    tile.setAttribute("aria-label","View menu for "+r.name);
    const art=node("div",undefined,"cover");
    art.dataset.food=r.cuisine;
    art.append(illustration(r),node("b","★ "+r.rating,"score"));
    const info=node("div",undefined,"place-body");
    info.append(node("strong",r.name),node("span",r.cuisine),
      node("small",r.eta_minutes+" min  ·  From "+money(r.min_price)));
    tile.append(art,info,icon("arrow"));
    return tile;
  }
  function filter() {
    const q=find.value.toLowerCase().trim(), field=sort.value;
    const hits=restaurants.filter(r=>(!cuisine || r.cuisine===cuisine) &&
      (r.name+" "+r.cuisine).toLowerCase().includes(q));
    hits.sort((a,b)=>field==="rating" ? b.rating-a.rating : a[field]-b[field]);
    $("#matches").textContent=hits.length+" open "+(hits.length===1?"restaurant":"restaurants");
    $("#places").replaceChildren(...hits.map(card));
    if (!hits.length) $("#places").append(node("p",restaurants.length?
      "No matches. Try another cuisine or clear your search.":"No open menus fit your preferences here. Try another city or budget.","no-results"));
    for(const b of $("#cuisines").children)b.setAttribute("aria-pressed",String(b.value===cuisine));
  }
  function resetFilters(){
    find.value="";cuisine="";sort.value="rating";filter();
    $("#cuisines").scrollLeft=0;
  }
  find.oninput=filter;
  sort.onchange=filter;
  async function load() {
    const id=++generation;
    menuRequest++;
    restaurants=[];
    $("#town").textContent=data.profile.city;
    $("#nearby").textContent="Finding open restaurants…";
    $("#places").textContent="Loading…";
    $("#cuisines").replaceChildren();
    $("#matches").textContent="";
    $("#menu-view").hidden=true; $("#directory").hidden=false;
    try{
      const result=await api("restaurants?limit=50");
      if(id!==generation)return;
      restaurants=result.restaurants;
      const types=[...new Set(restaurants.map(r=>r.cuisine))].sort();
      for(const value of ["",...types]){
        const btn=button(value||"All",()=>{cuisine=value;filter();});
        btn.value=value;
        $("#cuisines").append(btn);
      }
      resetFilters();
      const best=[], used=new Set();
      for(const r of restaurants)if(!used.has(r.cuisine)){
        best.push(r);used.add(r.cuisine);
      }
      const picks=[...best,...restaurants.filter(r=>!best.includes(r))].slice(0,3);
      $("#nearby").replaceChildren(...picks.map(card));
      if (!picks.length) $("#nearby").append(node("p","No open menus fit. Try a different budget or city.","no-results"));
      $("#see-all").textContent="View all ("+restaurants.length+") →";
    }catch(e){
      if(id!==generation)return;
      for(const dest of ["#nearby","#places"])$(dest).replaceChildren(button("Retry restaurants",load,"secondary"));
    }
  }
  async function menu(r) {
    const request=++menuRequest;
    listY=view==="places"?$("#timeline").scrollTop:0;
    $("#directory").hidden=true;$("#menu-view").hidden=false;
    navigate("places");
    const dest=$("#menu-list");
    dest.textContent="Opening "+r.name+"…";
    try {
      const result=await api("restaurants/"+encodeURIComponent(r.id)+"/menu");
      if(request!==menuRequest)return;
      // Display one card for identical seed rows, retaining price, spice and ETA differences.
      const unique=new Map();
      for (const d of result.dishes) {
        if (d.price>data.profile.budget)continue;
        const key=JSON.stringify([d.name,d.veg_type,d.jain_friendly,d.spice_level,d.allergens,d.price,d.eta_minutes,d.rating]);
        if(!unique.has(key))unique.set(key,d);
      }
      const choices=[...unique.values()].sort((a,b)=>b.rating-a.rating||a.price-b.price);
      const top=node("div",undefined,"menu-top");
      const meta=node("div");
      meta.append(node("h2",r.name),node("p",r.cuisine+"  ·  ★ "+r.rating+"  ·  "+r.city));
      top.append(illustration(r),meta);
      dest.replaceChildren(top);
      if(!result.restaurant.is_open || !choices.length){
        dest.append(node("p","No available dishes match your profile."));return;
      }
      dest.append(node("p",choices.length+" dishes within your saved budget. Select one to review it before checkout.","caption"));
      for(const d of choices){
        const line=button("",()=>send("Add "+d.id,false,"Add "+d.name+" from "+r.name),"menu-pick");
        const copy=node("span",d.name);
        copy.append(node("small",foodType(d)+"  ·  "+d.eta_minutes+" min  ·  ★ "+d.rating+"  ·  Spice "+d.spice_level+"/5"));
        if(d.allergens.length) copy.append(node("small","Contains "+d.allergens.join(", ").replaceAll("_"," ")));
        line.append(illustration(d),copy,node("b",money(d.price)+"  +"));
        dest.append(line);
      }
    }catch(err){
      if(request===menuRequest)dest.replaceChildren(button("Retry this menu",()=>menu(r),"secondary"));
    }
  }
  if(location.hash==="#restaurants") list();
  else navigate("home");
  window.addEventListener("hashchange",()=>{if(location.hash==="#restaurants")openList();});
  return {navigate,load,openList,card,menu,isChat:()=>view==="talk"};
}
