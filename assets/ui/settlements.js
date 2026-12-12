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
    test.lineWidth=.43;test.lineCap='round';
    for(let i=-18;i<=18;i++)for(let j=-18;j<=18;j++){
      let h=Math.imul(i+71,374761393)^Math.imul(j+61,668265263)^seed;
      h=Math.imul(h^(h>>>13),1274126177)>>>0;
      const u=(i+Math.trunc(i/3)*.42)*.246,v=(j+Math.trunc(j/3)*.48)*.215;
      const a=u-v+((h&15)-8)*.004,b=(u+v)*.58+((h>>4&15)-8)*.003;
      const r=Math.hypot(a,b);
      if(r<.49||!test.isPointInPath(mask,a,b)||!test.isPointInPath(mask,a,b-.12))continue;
      if(roadPaintCache.paths.some(path=>test.isPointInStroke(path,x+a,y+b-.07)))continue;
      const chimney=test.isPointInPath(mask,a+.06,b-.54);
      lots.push({a,b,h,r,chimney,rank:r+Math.abs(v)*.17+(h%100)*.004});
    }
    lots.sort((a,b)=>a.rank-b.rank);
    return {lots,mask};
  }
  function style(c){
    const era=c?.era?.index||1,known=c?.research?.known||[];
    if(era>=8||known.includes('modern_engineering'))return 5;
    if(known.includes('steam_power'))return 4;
    if(era>=7||known.includes('manufacturing'))return 3;
    return era>=6?2:era>=4?1:0;
  }
  function painter(g,age,stacks){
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
      if(age<2){floors=1;roof=age===0?['#b88947','#926433','#c09a58'][Math.abs(Math.floor(x+y))%3]:'#bc5937';}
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
      if(age<2){
        const roof=age?'#9f4129':'#bd8741';
        house(-10,4,1.3,roof);house(10,6,1.3,roof);
        poly('#e5c295',-15,5,0,13,16,5,2,-2);
        for(let i=-12;i<=12;i+=4){
          g.fillStyle='#fff0c6';g.fillRect(i,-10-Math.abs(i)*.5,2,20-Math.abs(i)*.5);
        }
        poly(roof,-18,-16,0,-7,18,-16,0,-26);
        poly('#f3d397',-18,-16,0,-7,-6,-20);
        poly('#804025',-6,-20,0,-7,18,-16,12,-28);
        return;
      }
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
      if(age<4){house(x,y,s,'#783f31',2);return;}
      g.save();g.translate(x,y);g.scale(s,s);
      oval(4,1,15,5,'#30241b66');
      poly('#a45034',-12,-15,1,-9,1,4,-12,-2);
      poly('#66382e',1,-9,12,-15,12,-2,1,4);
      poly('#535956',-12,-15,1,-9,12,-15,0,-21);
      for(let i=0;i<4;i++){
        g.fillStyle='#ffce76';g.fillRect(-10+i*3,-10+i*1.4,1.6,4);
        g.fillStyle='#291f22';g.fillRect(2+i*2.6,-6-i*1.4,1.6,5);
      }
      poly('#773626',2,-15,3,-34,6,-34,7,-15);
      g.fillStyle='#ca7952';g.fillRect(3,-33,1.5,17);
      g.fillStyle='#f1cca0';g.fillRect(2.6,-30,4,2);
      oval(4.5,-34,2.6,1.2,'#282320');
      g.restore();
      stacks.push([(x+4.5*s)/density,(y-34*s)/density,s]);
    }
    return {house,oval,tree,tower,civic,works,poly};
  }
  function paintTown(city,cid,{lots,mask},count,capital,age){
    const blocks=lots.slice(0,count),plan=city.plan?.counts||{};
    const radius=Math.ceil(Math.max(1,...blocks.map(p=>p.r+.45))*density);
    const canvas=document.createElement('canvas');
    canvas.width=canvas.height=radius*2;
    const g=canvas.getContext('2d');
    g.translate(radius,radius);g.scale(density,density);g.clip(mask);g.scale(1/density,1/density);
    const stacks=[],{oval,house,tree,tower,civic,works}=painter(g,age,stacks);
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
    // Keep the road bed visible beneath the district ground wash.
    g.save();g.globalCompositeOperation='destination-out';
    g.scale(density,density);g.translate(-cx(city.center),-cy(city.center));
    g.lineWidth=.22;g.strokeStyle='#000';g.setLineDash([]);
    for(const path of roadPaintCache.paths)g.stroke(path);
    g.restore();
    for(const {a,b,h,r,core,chimney} of blocks){
      if(core)continue;
      const x=a*density,y=b*density,s=.97+(h%31)/100;
      if(h%3===0||h%7===1){
        tree(x+10,y-4);tree(x+13,y-1);
      }
      if(age>=4&&r>.69&&h%100<(age===5?8:3)+Math.min(5,plan.industry||0)&&
         chimney)works(x,y,s);
      else if(age===3&&plan.industry&&r>1&&h%13===0)works(x,y,s);
      else if(age>=2&&plan.scholar&&h%19===0)tower(x,y,.84,true);
      else{
        const roof=age>=4&&h%4!==0?'#414c53':['#a3492b','#bc623a','#794435','#485965','#8c4028','#b36943'][h%6];
        house(x,y,age===0?s*.84:s,roof,1+Number(age>=3&&h%3===0)+Number(age>=4&&r<1.6)+Number(count>26&&r<1.4&&h%3!==0)+Number(count>96&&r<1&&h%2===0));
        if(plan.commerce&&h%9===0)house(x-6,y+6,.56,'#32605a');
      }
    }
    civic(capital,countryColor(cid));
    return {canvas,stacks,age,radius:radius/density,bottom:Math.max(.52,...blocks.map(p=>p.b+.24)),
      top:Math.min(-.74,...blocks.map(p=>p.b-.32))};
  }
  function facility(kind,age){
    const key=kind+age;
    if(facilities.has(key))return facilities.get(key);
    const canvas=document.createElement('canvas');canvas.width=canvas.height=2*density;
    const g=canvas.getContext('2d');g.translate(density,density);
    const stacks=[],{poly,oval,tree,house,works,tower}=painter(g,age,stacks);
    const yard=g.createRadialGradient(0,0,12,0,0,60);
    yard.addColorStop(0,'#d7b374ee');yard.addColorStop(1,'#58381e00');
    oval(0,0,60,60,yard);
    if(/FARM|GRANARY|IRRIGATION/.test(kind)){
      for(let i=0;i<8;i++){
        const x=i*7-42,y=i*3-3;
        poly(kind==='IRRIGATION'&&i%3===0?'#699b9c':i%2?'#b98237':'#ebbb57',x,y,x+31,y-17,x+37,y-14,x+6,y+3);
      }
      house(-9,3,2.3,'#a74e2d');tree(-28,8);
      if(age>=2&&kind.includes('GRANARY'))tower(13,9,1.6,false);
    }else if(/MINE|FORGE|FOUNDRY|WORKSHOP/.test(kind)){
      works(-14,-3,1.78);works(12,12,1.65);house(-13,19,1.5,'#484850');
    }else if(/MARKET|PORT/.test(kind)){
      for(let i=-1;i<=1;i++)for(let j=-1;j<=1;j++)
        house(i*22+j*7,j*13+6,1.09,(i+j)%2?'#b14328':'#46736f');
    }else if(age<2){
      house(-12,0,2.2,'#b88947');house(13,14,2,'#b88947');
    }else{
      house(0,12,2.6,'#405463',2);tower(-22,15,1.32,false);
      tower(18,7,1.7,kind==='TEMPLE');tree(30,14);tree(35,10);
    }
    const site={canvas,stacks};facilities.set(key,site);return site;
  }
  function prepare(owners){
    if(world!==WORLD){cache.clear();world=WORLD;}
    const reserved=new Set(),towns=new Map(),sites=[];
    for(const [a,b,type,cid] of STATE.buildings){
      if(type==='ROAD'||!dry([a,b],cid,owners))continue;
      reserved.add(tileKey(a,b));sites.push({p:[a,b],...facility(type,style(STATE.countries[cid]))});
    }
    for(const [a,b,type] of STATE.projects)if(type!=='ROAD')reserved.add(tileKey(a,b));
    for(const [cid,c] of Object.entries(STATE.countries))for(const city of c.cities||[]){
      const id=city.city_id,cells=district(city,cid,owners,reserved);
      if(!cells.length)continue;
      const key=JSON.stringify([cid,cells,city.plan?.counts,countryColor(cid)]);
      let town=cache.get(id);
      if(town?.key!==key||town.paths!==roadPaintCache.paths)
        town={key,paths:roadPaintCache.paths,...layout(city,cells)};
      const count=Math.min(town.lots.length,Math.max(0,Math.round(city.population/420)));
      const age=style(c);
      if(town.count!==count||town.age!==age)Object.assign(town,paintTown(city,cid,town,count,id===cid+'-C1',age),{count});
      town.x=cx(city.center);town.y=cy(city.center);
      towns.set(id,town);cache.set(id,town);
    }
    for(const id of cache.keys())if(!towns.has(id))cache.delete(id);
    frame=STATE;scene={towns,sites};
  }
  // Reuse a feathered soot sprite for each puff. livingPhase stops on pause.
  const puff=document.createElement('canvas');
  puff.width=puff.height=48;
  const brush=puff.getContext('2d'),soot=brush.createRadialGradient(24,24,0,24,24,24);
  soot.addColorStop(0,'#312e2b');soot.addColorStop(.52,'#433e38b8');soot.addColorStop(1,'#625d5600');
  brush.fillStyle=soot;brush.fillRect(0,0,48,48);
  function draw(owners,x0,y0,x1,y1){
    if(frame!==STATE||world!==WORLD)prepare(owners);
    function stamp({canvas,stacks},x,y,r){
      if(x+r<x0||x-r>x1||y+r<y0||y-r>y1)return;
      ctx.drawImage(canvas,x-r,y-r,2*r,2*r);
      if(fitScale*zoom<12)return;
      for(const [dx,dy,s] of stacks){
        const phase=livingMapEnabled?livingPhase:0;
        for(let i=0;i<10;i++){
          const t=(phase*.39+i/10+Math.abs(dx*13+dy))%1;
          const size=s*(.055+.14*t);
          ctx.globalAlpha=.63*(1-t);
          ctx.drawImage(puff,x+dx+s*(t*t*.46+Math.sin(t*11+dx+phase)*.045*t)-size,
            y+dy-t*.62*s-size,2*size,2*size);
        }
      }
      ctx.globalAlpha=1;
    }
    ctx.save();ctx.imageSmoothingEnabled=true;
    for(const town of scene.towns.values())stamp(town,town.x,town.y,town.radius);
    for(const site of scene.sites)stamp(site,cx(site.p),cy(site.p),1);
    ctx.restore();
  }
  return {draw,bounds:id=>scene?.towns.get(id)};
})();
