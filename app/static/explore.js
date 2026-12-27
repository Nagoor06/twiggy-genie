"use strict";

function createDiscovery() {
  const tabs=document.querySelectorAll("[data-page]");
  const find=$("#find"), sort=$("#sort"), search=$("#menu-search"), dest=$("#menu-list");
  const pages={home:"#welcome",places:"#explore",talk:"#messages"};
  const filters={"veg-only":["veg_only",true],"price-filter":["max_price",300],
    "rating-filter":["min_rating",4],"eta-filter":["max_eta_minutes",30]};
  let restaurants=[], cuisine="", view="home", listY=0, generation=0, menuRequest=0;
  let current=null, all=[], loading=false, failed=false, selected={};
  const matchRoute=()=>location.hash.match(/^#restaurants\/(R\d{3})$/i)?.[1].toUpperCase();

  function navigate(next) {
    view=next;
    $("#chat-ideas").hidden=next!=="talk";
    for(const [key,selector] of Object.entries(pages))$(selector).hidden=key!==next;
    for(const btn of tabs)btn.setAttribute("aria-pressed",String(btn.dataset.page===next));
    $("#timeline").scrollTop=next==="talk"?$("#timeline").scrollHeight:0;
    if(next!=="places" && location.hash.startsWith("#restaurants"))setURL("");
  }
  function setURL(hash) {
    if(location.hash===hash)return;
    try{history.replaceState(null,"",location.pathname+location.search+hash);}catch{/* Embedded browser. */}
  }
  function list() {
    menuRequest++;
    current=null;
    $("#menu-view").hidden=true;
    $("#directory").hidden=false;
    setURL("#restaurants");
    navigate("places");
    $("#timeline").scrollTop=listY;
  }
  function openList(){
    sheet.close();
    listY=0;
    list();
    if(!data){if(!connecting)boot();return;}
    if(failed){load();return;}
    if(!loading)filter();
  }
  for(const btn of tabs)btn.onclick=()=>{
    if(btn.dataset.page==="places")return openList();
    navigate(btn.dataset.page);
  };
  $("#see-all").onclick=$("#browse-empty").onclick=openList;
  $("#talk-now").onclick=()=>$("#mic").click();
  $("#back").onclick=list;

  // A single local atlas keeps 120 restaurant designs lightweight. The cuisine
  // selects the illustration, the branch name determines the stamp and print.
  function poster(r){
    const types=["South Indian","Chinese","Street Food","Healthy","North Indian","Seafood","Biryani","Desserts"];
    const words=r.name.split(" "),branch=words.pop();
    const initials=words.map(w=>w[0]).join("").slice(0,2);
    const hash=[...r.name].reduce((n,c)=>(n*31+c.charCodeAt(0))>>>0,0);
    const cell=Math.max(0,types.indexOf(r.cuisine))*2+((hash>>>3)%2);
    const art=node("div",undefined,"poster");
    art.setAttribute("aria-hidden","true");
    art.style.setProperty("--col",(cell%4)*100/3+"%");
    art.style.setProperty("--row",Math.floor(cell/4)*100/3+"%");
    art.style.setProperty("--tint",(hash%360)+"");
    art.style.setProperty("--tilt",(hash%15-7)+"deg");
    art.dataset.design=String((hash>>>6)%3);
    const seal=node("span",initials,"seal");
    seal.append(node("small","N° "+branch));
    art.append(node("i",undefined,"poster-food"),seal);
    return art;
  }
  function card(r, directory=false) {
    const tile=button("",()=>menu(r,directory),"place");
    tile.setAttribute("aria-label","View menu for "+r.name);
    const art=node("div",undefined,"cover");
    art.dataset.food=r.cuisine;
    art.append(poster(r),node("b","★ "+r.rating,"score"));
    const info=node("div",undefined,"place-body");
    info.append(node("strong",r.name),node("span",r.cuisine),
      node("small",r.eta_minutes+" min  ·  From "+money(r.min_price)));
    tile.append(art,info,icon("arrow"));
    return tile;
  }
  function filter(){
    if(loading||failed)return;
    const q=find.value.toLowerCase().trim(), field=sort.value;
    const hits=restaurants.filter(r=>(!cuisine||r.cuisine===cuisine)&&
      (r.name+" "+r.cuisine).toLowerCase().includes(q));
    hits.sort((a,b)=>field==="rating"?b.rating-a.rating:a[field]-b[field]);
    $("#matches").textContent=hits.length+" open "+(hits.length===1?"restaurant":"restaurants");
    $("#places").replaceChildren(...hits.map(r=>card(r,true)));
    if(!hits.length){
      const filtered=q||cuisine||Object.keys(selected).length;
      const empty=node("div",undefined,"no-results");
      empty.append(node("p",filtered?"No restaurants match these filters.":"No open menus fit this profile. Try another city or budget."));
      if(filtered)empty.append(button("Reset filters",()=>load(),"secondary"));
      $("#places").append(empty);
    }
    for(const b of $("#cuisines").children)b.setAttribute("aria-pressed",String(b.value===cuisine));
  }
  find.oninput=filter;
  sort.onchange=filter;
  for(const [id,[key,value]] of Object.entries(filters)){
    $("#"+id).onclick=()=>{
      if(!data)return;
      if(key in selected)delete selected[key];else selected[key]=value;
      load(true);
    };
  }
  function errorPanel(message, retry, label) {
    const panel=node("div",undefined,"no-results");
    panel.append(node("p",message),button(label,retry,"secondary"));
    return panel;
  }
  function failure(err, scoped=false){
    failed=true;
    loading=false;
    $("#matches").textContent="";
    for(const target of scoped?["#places"]:["#nearby","#places"]){
      const label=needsLogin?"Sign in":"Retry restaurants";
      $(target).replaceChildren(errorPanel(err.message,needsLogin?signInAgain:()=>data?load(scoped):boot(),label));
    }
  }
  async function load(scoped=false){
    const id=++generation;
    loading=true;
    failed=false;
    if(!scoped){
      selected={};cuisine="";find.value="";sort.value="rating";
      $("#cuisines").replaceChildren();
      $("#town").textContent=data.profile.city;
      $("#nearby").textContent="Finding open restaurants…";
      $("#directory").hidden=false;
      $("#menu-view").hidden=true;
      current=null;
      menuRequest++;
    }
    for(const [key,[param]] of Object.entries(filters))$("#"+key).setAttribute("aria-pressed",String(param in selected));
    $("#places").textContent="Loading restaurants…";
    $("#matches").textContent="";
    try{
      const result=await api("restaurants?"+new URLSearchParams({limit:50,...selected}));
      if(id!==generation)return;
      restaurants=result.restaurants;
      loading=false;
      if(!scoped){
        const types=[...new Set(restaurants.map(r=>r.cuisine))].sort();
        for(const value of ["",...types]){
          const btn=button(value||"All",()=>{cuisine=value;filter();});
          btn.value=value;$("#cuisines").append(btn);
        }
        const best=[], used=new Set();
        for(const r of restaurants)if(!used.has(r.cuisine)){best.push(r);used.add(r.cuisine);}
        const picks=[...best,...restaurants.filter(r=>!best.includes(r))].slice(0,3);
        $("#nearby").replaceChildren(...picks.map(r=>card(r)));
        if(!picks.length)$("#nearby").append(node("p","No open menus fit. Try a different budget or city.","no-results"));
        $("#see-all").textContent="View all ("+restaurants.length+") →";
      }
      filter();
      const rid=matchRoute();
      if(rid&&!scoped&&!current){
        const place=restaurants.find(r=>r.id===rid);
        if(place)menu(place);
        else {list();notify("That restaurant isn’t available for the current profile.");}
      }
    }catch(err){if(id===generation)failure(err,scoped);}
  }

  function fits(d, constraints){
    return d.price<=data.profile.budget&&(!constraints.veg_only||d.veg_type==="veg")&&
      (!constraints.max_price||d.price<=constraints.max_price)&&
      (!constraints.max_eta_minutes||d.eta_minutes<=constraints.max_eta_minutes);
  }
  function addDish(dish){
    if(busy)return notify("Please wait for the current request to finish.");
    const active=cart.restaurant, saved=cart.saved?.restaurant;
    const edit={dish_id:dish.id,expected_revision:cart.revision};
    if((!active || active.id===dish.restaurant_id) && saved?.id!==dish.restaurant_id){
      return editCart({...edit,mode:"add"});
    }
    // Bind choices to the basket the user saw, even if a refresh runs while open.
    const dialog=$("#basket-choice"), actions=$("#basket-actions");
    const offer=(label,change,style="secondary")=>actions.append(button(label,()=>{
      dialog.close();
      if(change)return editCart({...edit,...change});
    },style));
    actions.replaceChildren();
    const question=$("#basket-question");
    if(saved?.id===dish.restaurant_id){
      if(active){
        question.textContent="Add "+dish.name+" to your saved cart from "+saved.name+
          " and make it active? Your cart from "+active.name+" will be saved.";
        offer("Switch and add",{mode:"compare"},"primary");
      }else{
        question.textContent="Switch to your saved cart from "+saved.name+" first, then add "+dish.name+".";
        offer("Switch to this cart",{mode:"activate_saved",dish_id:""},"primary");
      }
    }else{
      question.textContent="Your "+money(cart.total)+" cart is from "+active.name+". "+
        dish.name+" is from "+current.name+". "+(saved?
          "Replacing the active cart keeps your saved cart from "+saved.name+".":
          "Keep them separate or replace your current cart?");
      if(!saved)offer("Keep both carts",{mode:"compare"},"primary");
      offer("Replace active cart",{mode:"replace_cart"});
    }
    offer("Cancel");
    modal(dialog);
  }
  // Update just the selected variant's controls. Rebuilding the dish grid
  // would lose search context, scroll position and the chosen portion sizes.
  function syncCart(){
    for(const slot of dest.querySelectorAll("[data-dish-id]")){
      const dish=all.find(d=>d.id===slot.dataset.dishId);
      if(!dish)continue;
      const saved=cart.saved?.restaurant.id===dish.restaurant_id;
      const line=(saved?cart.saved:cart).items.find(d=>d.id===dish.id);
      const key=[dish.id,saved,line?.quantity||0].join("/");
      if(slot.dataset.rendered===key)continue;
      const focus=Array.from(slot.querySelectorAll("button")).indexOf(document.activeElement);
      slot.dataset.rendered=key;
      if(line){
        slot.replaceChildren(controls(line,saved));
      }else{
        const pick=button("Add +",()=>addDish(dish),"menu-pick");
        pick.setAttribute("aria-label","Add "+dish.name+" for "+money(dish.price)+" to cart");
        slot.replaceChildren(pick);
      }
      if(focus>=0)(slot.querySelectorAll("button")[focus]||slot.querySelector("button")).focus({preventScroll:true});
    }
  }
  function dishCard(dishes, name){
    const card=node("article",undefined,"dish-card");
    const info=node("div",undefined,"dish-info");
    const title=node("h3",name);
    const meta=node("small"),tags=node("p",undefined,"allergen-line");
    const variant=node("select");
    variant.setAttribute("aria-label","Choose "+name+" variant");
    const art=illustration(dishes[0]);
    const head=node("div",undefined,"dish-head");
    info.append(title,meta);
    head.append(art,info);
    const foot=node("div",undefined,"dish-footer");
    const price=node("strong");
    const slot=node("div",undefined,"menu-quantity");
    const counts=new Map();
    dishes.forEach((d,i)=>{
      const type=d.name.match(/\((.+)\)$/)?.[1]||"Standard";
      const label=type+" · "+money(d.price)+" · "+d.eta_minutes+" min";
      const count=(counts.get(label)||0)+1;
      counts.set(label,count);
      variant.add(new Option(label+(count>1?" ("+count+")":""),String(i)));
    });
    function update(){
      const d=dishes[Number(variant.value)];
      meta.textContent=foodType(d)+" · ★ "+d.rating+" · "+d.eta_minutes+" min · Spice "+d.spice_level+"/5";
      tags.textContent=d.allergens.length?"Contains "+d.allergens.join(", ").replaceAll("_"," "):"No allergens listed";
      price.textContent=money(d.price);
      slot.dataset.dishId=d.id;
    }
    variant.onchange=()=>{update();syncCart();};
    foot.append(price,slot);
    card.append(head,tags);
    if(dishes.length>1)card.append(variant);
    else card.append(node("span",dishes[0].name.match(/\((.+)\)$/)?.[1]||"Standard portion","single-portion"));
    card.append(foot);
    update();
    return card;
  }
  function showDishes(){
    const grid=$("#dish-grid");
    if(!grid||!current)return;
    const words=search.value.toLowerCase().trim().split(/\s+/);
    const groups=new Map();
    for(const dish of all){
      if(!words.every(word=>dish.name.toLowerCase().includes(word)))continue;
      const name=dish.name.split(" (")[0];
      if(!groups.has(name))groups.set(name,[]);
      groups.get(name).push(dish);
    }
    $("#dish-count").textContent=groups.size+(groups.size===1?" dish":" dishes");
    grid.replaceChildren(...Array.from(groups,([name,items])=>dishCard(items,name)));
    syncCart();
    if(!groups.size)grid.append(errorPanel("No dish matches your search.",()=>{search.value="";showDishes();},"Clear search"));
  }
  search.oninput=()=>{showDishes();$("#timeline").scrollTop=0;};
  async function menu(r,directory=false){
    if(!data)return boot();
    const request=++menuRequest;
    if(!current)listY=view==="places"?$("#timeline").scrollTop:0;
    find.blur();search.value="";search.disabled=true;
    current=r;
    const constraints=directory?{...selected}:{};
    $("#directory").hidden=true;$("#menu-view").hidden=false;
    navigate("places");
    setURL("#restaurants/"+r.id);
    dest.replaceChildren(node("p","Opening "+r.name+"…","thinking"));
    try{
      const result=await api("restaurants/"+encodeURIComponent(r.id)+"/menu");
      if(request!==menuRequest)return;
      current=result.restaurant;
      if(!current.is_open){
        dest.replaceChildren(errorPanel("This restaurant is closed.",list,"Browse restaurants"));return;
      }
      const unique=new Map();
      for(const d of result.dishes){
        if(!fits(d,constraints))continue;
        const key=JSON.stringify([d.name,d.veg_type,d.jain_friendly,d.spice_level,d.allergens,d.price,d.eta_minutes,d.rating]);
        if(!unique.has(key))unique.set(key,d);
      }
      all=[...unique.values()].sort((a,b)=>a.price-b.price||b.rating-a.rating||a.eta_minutes-b.eta_minutes);
      const top=node("div",undefined,"menu-top"), meta=node("div");
      meta.append(node("small",current.cuisine+" · "+current.city),node("h2",current.name),
        node("p","★ "+current.rating+"  ·  Open"+(all.length?"  ·  From "+money(all[0].price):"")));
      top.append(meta,poster(current));
      dest.replaceChildren(top);
      if(!all.length){dest.append(errorPanel("No dishes fit your preferences and filters.",list,"Browse restaurants"));return;}
      const heading=node("div",undefined,"menu-heading");
      const count=node("b");count.id="dish-count";
      heading.append(count,node("span","Review before ordering"));
      const grid=node("div");grid.id="dish-grid";
      dest.append(heading,grid,node("p","Allergen information comes from the menu. Cross-contact is unknown.","caption"));
      search.disabled=false;
      showDishes();
    }catch(err){
      if(request!==menuRequest)return;
      dest.replaceChildren(errorPanel(err.message,needsLogin?signInAgain:()=>menu(r,directory),needsLogin?"Sign in":"Retry this menu"));
    }
  }
  if(location.hash.startsWith("#restaurants"))navigate("places");
  else navigate("home");
  window.addEventListener("hashchange",()=>{
    if(!location.hash.startsWith("#restaurants"))return;
    const item=restaurants.find(r=>r.id===matchRoute());
    if(item)menu(item);else openList();
  });
  return {navigate,load,openList,card,menu,failure,syncCart,
    isChat:()=>view==="talk",inRestaurants:()=>view==="places"};
}
