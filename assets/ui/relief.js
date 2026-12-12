/* Painted relief for the satellite atlas. All texture is anchored to world
   coordinates and generated once per map, outside the animation loop. */
const cartography = (() => {
  const palette = {
    forest:[74,109,75], rainforest:[51,99,77], grassland:[151,164,96],
    wetland:[99,144,110], savanna:[179,165,88], steppe:[173,156,99],
    desert:[216,177,113], tundra:[155,154,126], alpine:[143,137,120]
  };
  function land(t){
    const c=palette[t[3]]||palette.grassland;
    const dry=1-Math.min(1,t[8]/1200);
    return rgb(mix(c,[172,128,75],dry*.18));
  }
  function random(seed){
    let s=seed|0;
    return ()=>{
      s=(Math.imul(s,1664525)+1013904223)>>>0;
      return s/4294967296;
    };
  }

  // Seamless multi-scale noise, shared by the rock, stipple and vegetation passes.
  function noiseTable(rand){
    const field=new Float32Array(512*512);
    for(let period=64;period>=1;period/=2){
      const n=512/period,lattice=new Float32Array(n*n);
      for(let i=0;i<lattice.length;i++)lattice[i]=rand()*2-1;
      const weight=Math.pow(period/64,.46);
      for(let y=0;y<512;y++){
        let v=(y%period)/period;
        v=v*v*(3-2*v);
        const row=Math.floor(y/period)*n,next=(row+n)%(n*n);
        for(let x=0;x<512;x++){
          const a=Math.floor(x/period),b=(a+1)%n;
          let u=(x%period)/period;
          u=u*u*(3-2*u);
          const top=lattice[row+a]*(1-u)+lattice[row+b]*u;
          const bottom=lattice[next+a]*(1-u)+lattice[next+b]*u;
          field[y*512+x]+=(top+(bottom-top)*v)*weight;
        }
      }
    }
    return field;
  }

  // Filter elevation, distance from water and canopy density independently
  // from the exact hex mask. Relief may cross edges, land ownership never does.
  function surface(world,base,res,water){
    const small=document.createElement('canvas'),work=document.createElement('canvas');
    const k=4;
    small.width=Math.ceil(base.width*k/res);
    small.height=Math.ceil(base.height*k/res);
    const brush=small.getContext('2d');
    brush.fillStyle='#000';
    brush.fillRect(0,0,small.width,small.height);
    brush.setTransform(k,0,0,k,k,k);
    for(const t of world.tiles){
      if(!t[2]||water.has(tileKey(t[0],t[1])))continue;
      const trees=t[3]==='forest'||t[3]==='rainforest';
      brush.fillStyle='rgb('+Math.min(255,Math.round(Math.max(0,t[7])/16))+',255,'+(trees?255:0)+')';
      hexPath(cx(t),cy(t),1.13,brush);brush.fill();
    }
    work.width=base.width;work.height=base.height;
    const g=work.getContext('2d');
    g.filter='blur('+(.62*res)+'px)';
    g.drawImage(small,0,0,small.width*res/k,small.height*res/k);
    g.filter='none';
    const data=g.getImageData(0,0,base.width,base.height).data;
    work.width=small.width=0;
    return data;
  }

  function paint(world,base,res,water){
    const rand=random((world.metadata.seed||0)^0x45ab8391);
    const noise=noiseTable(rand),field=surface(world,base,res,water);
    const w=base.width,h=base.height,g=base.getContext('2d');
    const image=g.getImageData(0,0,w,h),pixels=image.data;
    const ridge=new Float32Array(512*512);
    for(let i=0;i<ridge.length;i++){
      const offset=(i+110935)&262143;
      ridge[i]=Math.abs(noise[i]+.38*noise[offset])+.21*noise[offset];
    }
    // Soft palette transitions, with a separate hard mask for water.
    const copy=document.createElement('canvas');
    copy.width=w;copy.height=h;
    const cg=copy.getContext('2d');
    cg.filter='blur('+(.43*res)+'px)';cg.drawImage(base,0,0);
    const tint=cg.getImageData(0,0,w,h).data;
    copy.width=0;
    const stride=w*4;
    for(let y=0;y<h;y++){
      for(let x=0;x<w;x++){
        const i=4*(y*w+x);
        if(!pixels[i+3])continue;
        const u=(x+((y*3)>>4))&511,v=(y+(x>>3))&511;
        const j=(v<<9)+u;
        const n=noise[j],fine=noise[((y*4&511)<<9)+(x*3&511)];
        const grain=(rand()-.5)*13;
        const mask=field[i+1]/255;
        let r=pixels[i],green=pixels[i+1],b=pixels[i+2];
        if(b>r&&b>green){
          const inland=r>32;
          const shelf=Math.min(1,mask*1.92);
          const light=grain*.38+fine*1.6+n*2;
          const foam=Math.max(0,shelf-.63)*70;
          const ripple=noise[(((y*11+Math.floor(n*6))&511)<<9)+(x&511)]*4;
          const shimmer=light+ripple+foam;
          const depth=inland ? .55 : Math.min(.36,Math.max(0,(tint[i+2]-56)/113));
          const a=Math.min(1,depth+shelf*.79);
          r=12+a*38+shimmer;
          green=42+a*89+shimmer;
          b=56+a*82+shimmer;
        }else{
          const altitude=field[i]/255;
          const west=x>0?field[i-4]:field[i],north=y>0?field[i-stride]:field[i];
          const east=x<w-1?field[i+4]:field[i],south=y<h-1?field[i+stride]:field[i];
          const slope=(east-west+south-north)*res*.23;
          const crag=(ridge[(((v+1)&511)<<9)+((u+1)&511)]-ridge[(((v-1)&511)<<9)+((u-1)&511)])*2.5;
          const mountains=Math.min(1,altitude*1.45);
          const rock=Math.min(.94,Math.max(0,(altitude-.33)*3.3+n*.24));
          const snow=Math.min(.94,Math.max(0,(altitude-.65)*5.4+ridge[j]*.49-.26+fine*.12));
          const trees=field[i+2]/255;
          const sand=r>195&&green>140;
          const dunes=sand?Math.sin(y*.48+x*.17+3*n+fine*.33)*7:0;
          const canopy=trees*(fine*16-Math.abs(n)*9);
          const shore=Math.max(0,1-mask*1.36);
          const light=Math.max(-68,Math.min(72,slope+crag*(5+mountains*mountains*54)))+grain*.82+n*8+fine*3+canopy+dunes;
          const blend=.68*Math.min(1,mask*1.15);
          r+=(tint[i]-r)*blend;green+=(tint[i+1]-green)*blend;b+=(tint[i+2]-b)*blend;
          r+=(142-r)*rock;green+=(132-green)*rock;b+=(116-b)*rock;
          r+=(220-r)*snow;green+=(220-green)*snow;b+=(208-b)*snow;
          r+=light+shore*82;green+=light*.94+shore*52;b+=light*.81+shore*27;
        }
        pixels[i]=r;pixels[i+1]=green;pixels[i+2]=b;
      }
    }
    g.putImageData(image,0,0);
    // A few fine, broken crests in the open sea, printed into the static chart.
    g.save();
    g.lineCap='round';
    for(const t of world.tiles){
      if(t[2]||water.has(tileKey(t[0],t[1]))||rand()>.36)continue;
      const x=cx(t)+rand()-.5,y=cy(t)+rand()-.5;
      for(let i=0;i<3;i++){
        const dx=x+rand()*.37,dy=y+i*.095,l=.05+rand()*.26;
        g.beginPath();g.moveTo(dx-l,dy);g.quadraticCurveTo(dx,dy-.06,dx+l,dy);
        g.lineWidth=.036;g.strokeStyle='rgba(195,218,197,'+(.07+rand()*.18)+')';g.stroke();
      }
    }
    g.restore();
  }


  // Small transparent engravings, reused only at the closest zoom levels.
  function engraving(biome,variant){
    const woods=biome==='forest'||biome==='rainforest',desert=biome==='desert';
    if(!woods&&!desert&&biome!=='wetland'&&biome!=='grassland')return null;
    const rand=random((variant+113)*164729),sprite=document.createElement('canvas');
    sprite.width=sprite.height=144;
    const g=sprite.getContext('2d');
    g.setTransform(72,0,0,72,72,72);
    hexPath(0,0,.99,g);g.clip();
    if(woods){
      const grove=Array.from({length:35+Math.floor(rand()*28)},()=>[rand()*1.8-.9,rand()*1.9-.94,.07+rand()*.12]);
      grove.sort((a,b)=>a[1]-b[1]);
      for(const [x,y,s] of grove){
        g.save();g.translate(x,y);g.scale(s,s);
        g.fillStyle='#12271877';g.beginPath();g.ellipse(.34,.04,.7,.24,.22,0,Math.PI*2);g.fill();
        g.fillStyle='#162e23';g.fillRect(-.045,-.35,.09,.46);
        if(biome==='rainforest'||rand()<.35){
          g.fillStyle='#203f2de0';g.beginPath();g.arc(0,-.51,.5,0,Math.PI*2);g.fill();
          g.fillStyle=rand()<.5?'#719250':'#567942';g.beginPath();g.arc(-.13,-.66,.33,0,Math.PI*2);g.fill();
        }else{
          g.fillStyle='#173a2a';g.beginPath();g.moveTo(0,-1.6);g.lineTo(.48,-.08);g.lineTo(-.44,-.08);g.fill();
          g.fillStyle=rand()<.6?'#7e9553':'#59804b';g.beginPath();g.moveTo(0,-1.6);g.lineTo(-.04,-.15);g.lineTo(-.4,-.18);g.fill();
        }
        g.restore();
      }
    }else{
      const count=desert?5:biome==='wetland'?16:10;
      for(let i=0;i<count;i++){
        const x=rand()*1.6-.8,y=rand()*1.6-.8,length=(desert ? .42 : .1)*(.4+rand());
        g.lineWidth=desert ? .025 : .016;
        g.beginPath();g.moveTo(x-length,y);g.quadraticCurveTo(x,y-length*.55,x+length,y+.04);
        g.strokeStyle=desert?'#ffde9890':'#f1dea56b';g.stroke();
        g.translate(0,.028);g.strokeStyle='#5239184a';g.stroke();g.translate(0,-.028);
      }
    }
    return sprite;
  }

  function contours(painter,shore,riverRim,lakeRim,riverBody){
    // Follow the actual downstream links. Clip the wash to water hexes so even
    // tight meanders never paint a road or a buildable tile blue.
    painter.save();
    painter.clip(riverBody);
    painter.lineCap='round';painter.lineJoin='round';
    const channels=new Path2D();
    for(const chain of buildRiverChains()){
      const points=sampleRiver(chain,6);
      channels.moveTo(points[0].x,points[0].y);
      for(const p of points)channels.lineTo(p.x,p.y);
    }
    for(const [width,color] of [[1.3,'#1c616d52'],[.95,'#184c6270'],[.58,'#1850667d']]){
      painter.strokeStyle=color;painter.lineWidth=width;painter.stroke(channels);
    }
    painter.strokeStyle='#c3ded34a';painter.setLineDash([.24,.65,.6,1.75]);
    painter.lineWidth=.065;painter.stroke(channels);
    painter.restore();
    painter.save();painter.lineCap='round';painter.lineJoin='round';
    for(const path of [shore,riverRim,lakeRim]){
      painter.strokeStyle='#142f317a';painter.lineWidth=.22;painter.stroke(path);
      painter.strokeStyle=path===shore?'#f4dba5df':'#b1d2b8a8';
      painter.lineWidth=.084;painter.stroke(path);
    }
    painter.restore();
  }
  function grid(ctx,atlas,scale,first,last){
    if(scale<5)return;
    ctx.save();
    ctx.strokeStyle='rgba(42,34,22,'+Math.min(.32,.06+(scale-5)*.011)+')';
    ctx.lineWidth=Math.min(.08,.87/scale);
    for(let row=first;row<=last;row++)if(atlas.grid[row])ctx.stroke(atlas.grid[row]);
    ctx.restore();
  }
  return {land,paint,engraving,contours,grid};
})();
