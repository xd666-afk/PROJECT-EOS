// Satellite miniatures. Distances are in hex radii. No simulation state is mutated.
const settlements=(()=>{
  const density=84,cache=new Map(),facilities=new Map();
  let world,frame,scene;
  function dry(p,cid,owners){
    const k=tileKey(...p),t=getTile(...p);
    return owners[k]===cid&&t?.[2]&&!t[5]&&!t[11]&&t[3]!=='lake'&&
      !atlas.lakes.has(k)&&!atlas.riverTileSet.has(k);
  }
  function district(city,cid,owners,reserved){
    const cells=new Map(),connected=[];
    for(const {coord,water} of city.tiles_detail||[]){
      if(!water&&!reserved.has(tileKey(...coord))&&dry(coord,cid,owners))cells.set(tileKey(...coord),coord);
    }
    if(dry(city.center,cid,owners))connected.push(city.center);
    cells.delete(tileKey(...city.center));
    for(const p of connected)for(const q of hexNeighbors(...p)){
      if(cells.delete(tileKey(...q)))connected.push(q);
    }
    return connected;
  }
  // A fixed street lattice keeps each house on its lot as the outskirts fill in.
  function layout(city,cells){
    const x=cx(city.center),y=cy(city.center),lots=[],mask=new Path2D();
    const seed=city.center[0]*71+city.center[1]*151;
    for(const p of cells)traceAtlasHex(mask,cx(p)-x,cy(p)-y,1.001);
    const test=document.createElement('canvas').getContext('2d');
    for(let i=-18;i<=18;i++)for(let j=-18;j<=18;j++){
      let h=Math.imul(i+71,374761393)^Math.imul(j+61,668265263)^seed;
      h=Math.imul(h^(h>>>13),1274126177)>>>0;
      const u=(i+Math.trunc(i/3)*.42)*.246,v=(j+Math.trunc(j/3)*.48)*.215;
      const a=u-v+((h&15)-8)*.004,b=(u+v)*.58+((h>>4&15)-8)*.003;
      const r=Math.hypot(a,b);
      if(r<.49||!test.isPointInPath(mask,a,b)||!test.isPointInPath(mask,a,b-.12))continue;
      lots.push({a,b,h,r,rank:r+Math.abs(v)*.17+(h%100)*.004});
    }
    lots.sort((a,b)=>a.rank-b.rank);
    return {lots,mask};
  }
  function painter(g){
    function poly(color,...points){
      g.beginPath();g.moveTo(points[0],points[1]);
      for(let i=2;i<points.length;i+=2)g.lineTo(points[i],points[i+1]);
      g.closePath();g.fillStyle=color;g.fill();
      g.lineWidth=.55;g.strokeStyle='#37291d99';g.stroke();
    }
    function oval(x,y,w,h,color){
      g.fillStyle=color;g.beginPath();g.ellipse(x,y,w,h,0,0,Math.PI*2);g.fill();
    }
    function tree(x,y){
      oval(x+2,y,3,1.5,'#3d311c66');oval(x,y-2,2.4,4,'#35402b');
      oval(x-.7,y-3.4,1.8,2.7,'#77804a');oval(x-1,y-5,1,.8,'#a9a356');
    }
    function house(x,y,size,roof,floors=1){
      g.save();g.translate(x,y);g.scale(size,size);
      const t=-4*floors;
      oval(2,1,11,4,'#39271977');
      poly('#f4d9a3',-9,-2,-1,2,-1,t+2,-5,t-5,-9,t-2);
      poly('#947359',-1,2,9,-3,9,t-3,-1,t+2);
      poly('#fff1bf',-10,t-2,-5,t-6,5,t-11,0,t-7);
      poly(roof,-5,t-6,5,t-11,10,t-3,-1,t+3);
      g.fillStyle='#392e2b';g.fillRect(-6,-4,2,4);
      for(let n=0;n<floors;n++)for(let i=0;i<3;i++){
        g.fillStyle=i===1&&n===0?'#ffd98a':'#44322a';
        g.fillRect(i*2.8,-2-i*1.4-n*4,1.4,2.4);
      }
      g.restore();
    }
    function tower(x,y,s,spire){
      g.save();g.translate(x,y);g.scale(s,s);
      poly('#f9dfa5',-5,-2,1,1,1,-16,-5,-19);
      poly('#ac8055',1,1,6,-2,6,-19,1,-16);
      poly('#708682',-7,-18,0,spire?-34:-26,1,-15);
      poly('#273d45',1,-15,0,spire?-34:-26,8,-19);
      g.fillStyle='#403434';g.fillRect(-3,-14,2,4);g.fillRect(3,-14,1.7,4);
      oval(0,spire?-34:-26,1.2,1.2,'#f8cd70');g.restore();
    }
    function civic(capital,color){
      oval(3,4,27,10,'#49372888');
      house(-10,4,1.24,'#456269',2);house(10,6,1.32,'#374954',2);
      house(0,12,1.3,'#805037',2);
      tower(0,-2,1.2,capital);
      if(capital){tower(-16,7,.73,false);tower(16,9,.73,false);}
      const top=capital?-57:-48;
      g.fillStyle='#342c23';g.fillRect(0,top,1,16);
      poly(color,1,top,16,top+2,12,top+6,16,top+10,1,top+8);
      g.fillStyle='#fff1b8';g.fillRect(3,top+2,2,5);
    }
    function works(x,y,s){
      house(x,y,s,'#783f31',2);
      g.fillStyle='#643527';g.fillRect(x+3*s,y-21*s,3*s,15*s);
      g.fillStyle='#edbe82';g.fillRect(x+3*s,y-20*s,s,12*s);
    }
    return {house,oval,tree,tower,civic,works,poly};
  }
  function paintTown(city,cid,{lots,mask},count,capital){
    const blocks=lots.slice(0,count),plan=city.plan?.counts||{};
    const radius=Math.ceil(Math.max(1,...blocks.map(p=>p.r+.45))*density);
    const canvas=document.createElement('canvas');
    canvas.width=canvas.height=radius*2;
    const g=canvas.getContext('2d');
    g.translate(radius,radius);g.scale(density,density);g.clip(mask);g.scale(1/density,1/density);
    const {oval,house,tree,tower,civic,works}=painter(g);
    blocks.push({a:0,b:0,core:true});
    blocks.sort((a,b)=>a.b-b.b);
    for(const {a,b,core} of blocks){
      const x=a*density,y=b*density;
      const width=core?53:32;
      const ground=g.createRadialGradient(x,y,0,x,y,width);
      ground.addColorStop(0,'#d1a677be');
      ground.addColorStop(.48,'#91705399');
      ground.addColorStop(1,'#74533500');
      oval(x,y,width,width,ground);
      if(core)continue;
      g.beginPath();g.moveTo(x-16,y+2);g.lineTo(x,y+11);g.lineTo(x+16,y+2);
      g.lineWidth=2.2;g.strokeStyle='#ffe1a199';g.stroke();
    }
    for(const {a,b,h,r,core} of blocks){
      if(core)continue;
      const x=a*density,y=b*density,s=.97+(h%31)/100;
      if(h%3===0||h%7===1){
        tree(x+10,y-4);tree(x+13,y-1);
      }
      if(plan.industry&&r>1&&h%13===0)works(x,y,s);
      else if(plan.scholar&&h%19===0)tower(x,y,.84,true);
      else{
        const roof=['#a3492b','#bc623a','#794435','#485965','#8c4028','#b36943'][h%6];
        house(x,y,s,roof,1+Number(count>26&&r<1.4&&h%3!==0)+Number(count>96&&r<1&&h%2===0));
        if(plan.commerce&&h%9===0)house(x-6,y+6,.56,'#32605a');
      }
    }
    civic(capital,countryColor(cid));
    return {canvas,radius:radius/density,bottom:Math.max(.52,...blocks.map(p=>p.b+.24)),
      top:Math.min(-.74,...blocks.map(p=>p.b-.32))};
  }
  function facility(kind){
    if(facilities.has(kind))return facilities.get(kind);
    const canvas=document.createElement('canvas');canvas.width=canvas.height=2*density;
    const g=canvas.getContext('2d');g.translate(density,density);
    const {poly,oval,tree,house,works,tower}=painter(g);
    const yard=g.createRadialGradient(0,0,12,0,0,60);
    yard.addColorStop(0,'#d7b374ee');yard.addColorStop(1,'#58381e00');
    oval(0,0,60,60,yard);
    if(/FARM|GRANARY|IRRIGATION/.test(kind)){
      for(let i=0;i<8;i++){
        const x=i*7-42,y=i*3-3;
        poly(kind==='IRRIGATION'&&i%3===0?'#699b9c':i%2?'#b98237':'#ebbb57',x,y,x+31,y-17,x+37,y-14,x+6,y+3);
      }
      house(-9,3,2.3,'#a74e2d');tree(-28,8);
      if(kind.includes('GRANARY'))tower(13,9,1.6,false);
    }else if(/MINE|FORGE|FOUNDRY|WORKSHOP/.test(kind)){
      works(-14,-3,2.3);works(12,12,2.1);house(-13,19,1.5,'#484850');
    }else if(/MARKET|PORT/.test(kind)){
      for(let i=-1;i<=1;i++)for(let j=-1;j<=1;j++)
        house(i*22+j*7,j*13+6,1.09,(i+j)%2?'#b14328':'#46736f');
    }else{
      house(0,12,2.6,'#405463',2);tower(-22,15,1.32,false);
      tower(18,7,1.7,kind==='TEMPLE');tree(30,14);tree(35,10);
    }
    facilities.set(kind,canvas);return canvas;
  }
  function prepare(owners){
    if(world!==WORLD){cache.clear();world=WORLD;}
    const reserved=new Set(),towns=new Map(),sites=[];
    for(const [a,b,type,cid] of STATE.buildings){
      if(type==='ROAD'||!dry([a,b],cid,owners))continue;
      reserved.add(tileKey(a,b));sites.push({p:[a,b],type});
    }
    for(const [a,b,type] of STATE.projects)if(type!=='ROAD')reserved.add(tileKey(a,b));
    for(const [cid,c] of Object.entries(STATE.countries))for(const city of c.cities||[]){
      const id=city.city_id,cells=district(city,cid,owners,reserved);
      if(!cells.length)continue;
      const key=JSON.stringify([cid,cells,city.plan?.counts,countryColor(cid)]);
      let town=cache.get(id);
      if(town?.key!==key)town={key,...layout(city,cells)};
      const count=Math.min(town.lots.length,Math.max(0,Math.round(city.population/420)));
      if(town.count!==count)Object.assign(town,paintTown(city,cid,town,count,id===cid+'-C1'),{count});
      town.x=cx(city.center);town.y=cy(city.center);
      towns.set(id,town);cache.set(id,town);
    }
    for(const id of cache.keys())if(!towns.has(id))cache.delete(id);
    frame=STATE;scene={towns,sites};
  }
  function draw(owners,x0,y0,x1,y1){
    if(frame!==STATE||world!==WORLD)prepare(owners);
    function stamp(canvas,x,y,r){
      if(x+r<x0||x-r>x1||y+r<y0||y-r>y1)return;
      ctx.drawImage(canvas,x-r,y-r,2*r,2*r);
    }
    ctx.save();ctx.imageSmoothingEnabled=true;
    for(const {canvas,x,y,radius} of scene.towns.values())stamp(canvas,x,y,radius);
    for(const {p,type} of scene.sites)stamp(facility(type),cx(p),cy(p),1);
    ctx.restore();
  }
  return {draw,bounds:id=>scene?.towns.get(id)};
})();
