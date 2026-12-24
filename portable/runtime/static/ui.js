const $ = selector => document.querySelector(selector);
const auth = $('#auth');
if (auth) {
  function choose(mode, station) {
    const register = mode === 'register';
    $('#registration').disabled = $('#registration').hidden = !register;
    auth.querySelector('[name=password]').minLength = register ? 10 : 1;
    auth.querySelector('form').dispatchEvent(new Event('validate-mode'));
    $('#dialog-title').textContent = register ? 'Регистрация' : 'Вход в Контакт';
    $('#reason').textContent = station ? 'Для аренды на станции «'+station+'» войдите в аккаунт.' : '';
    auth.querySelector('form').action = '/account/'+mode;
    auth.querySelector('[name=password]').autocomplete = register ? 'new-password' : 'current-password';
    $('#submit-auth').textContent = register ? 'Создать аккаунт' : 'Войти';
    $('.toggle').textContent = register ? 'Уже есть аккаунт? Войти' : 'Создать аккаунт';
    $('.toggle').onclick = () => choose(register ? 'login' : 'register');
  }
  document.querySelectorAll('[data-auth]').forEach(button => {
    button.onclick = () => {
      choose(button.dataset.auth, button.dataset.place);
      auth.showModal();
      auth.querySelector('[name=login]').focus();
    };
  });
  $('.close').onclick = () => auth.close();
  auth.onclick = e => { if (e.target === auth && !auth.matches(':hover')) auth.close(); };
}
document.querySelectorAll('[data-preview]').forEach(button => {
  const dialog = document.getElementById(button.dataset.preview);
  const submit = dialog.querySelector('[type=submit]');
  button.onclick = () => {
    submit.disabled = false;
    dialog.showModal();
  };
  dialog.querySelector('[data-cancel]').onclick = () => dialog.close();
  dialog.onsubmit = event => {
    if (!dialog.open || submit.disabled) event.preventDefault();
    else submit.disabled = true;
  };
});
document.querySelectorAll('.rotate').forEach(button => {
  button.onclick = () => confirm(button.getAttribute('aria-label')+'? Старый токен перестанет действовать.');
});
if ($('.city')) {
  const view = $('.viewport'), tiles = $('.tiles'), status = $('#map-status');
  const rows = [...document.querySelectorAll('.station')];
  const pins = [...document.querySelectorAll('.pin')];
  // World coordinates in Web Mercator, normalized to [0, 1].
  function project(pin) {
    const lat = Number(pin.dataset.lat) * Math.PI / 180;
    return {x: 0.5 + Number(pin.dataset.lon)/360,
            y: 0.5 - Math.asinh(Math.tan(lat))/(2*Math.PI)};
  }
  const points = new Map(pins.map(pin => [pin, project(pin)]));
  const images = new Map();
  let zoom, center, minZoom, pending;
  const size = () => 256 * 2 ** zoom;
  function fit() {
    const visible = pins.filter(pin => !pin.hidden);
    const coords = (visible.length ? visible : pins).map(pin => points.get(pin));
    if(!coords.length) return;
    const xs=coords.map(p=>p.x), ys=coords.map(p=>p.y);
    const left=Math.min(...xs), top=Math.min(...ys);
    const dx=Math.max(...xs)-left, dy=Math.max(...ys)-top;
    center = {x:left+dx/2, y:top+dy/2};
    const scale = Math.min(Math.max(150,view.clientWidth-(view.clientWidth<480?64:128))/dx,
                           Math.max(100,view.clientHeight-158)/dy);
    zoom=Math.min(16, Math.log2(scale/256));
    minZoom=11;
    paint();
  }
  function report() {
    const anyLoaded = [...images.values()].some(img=>img.classList.contains('loaded'));
    status.hidden = anyLoaded;
    if(!anyLoaded) status.textContent = [...images.values()].some(img=>img.complete && !img.naturalWidth)
      ? 'Карта недоступна. Показаны точки по координатам.' : 'Загрузка карты…';
  }
  function paint() {
    if(!center) return;
    const w=view.clientWidth, h=view.clientHeight, world=size();
    const x0=center.x*world-w/2, y0=center.y*world-h/2;
    const z=Math.round(zoom), side=world/(2**z);
    const keep=new Set();
    for(let x=Math.floor(x0/side); x*side<x0+w; x++) {
      for(let y=Math.floor(y0/side); y*side<y0+h; y++) {
        const key=z+'/'+x+'/'+y;
        keep.add(key);
        let img=images.get(key);
        if(!img) {
          img=new Image();
          img.alt='';
          img.onload=()=>{img.classList.add('loaded'); report();};
          img.onerror=report;
          img.src='https://tile.openstreetmap.org/'+key+'.png';
          tiles.append(img);
          images.set(key,img);
        }
        const left=Math.round(x*side-x0), top=Math.round(y*side-y0);
        img.style.left=left+'px';
        img.style.top=top+'px';
        img.style.width=(Math.round((x+1)*side-x0)-left)+'px';
        img.style.height=(Math.round((y+1)*side-y0)-top)+'px';
      }
    }
    for(const [key,img] of images) if(!keep.has(key)) {
      img.remove();
      images.delete(key);
    }
    view.classList.toggle('compact',zoom<13.25);
    view.classList.toggle('dense',zoom<12.85);
    for(const [pin,p] of points) {
      pin.style.left=(p.x*world-x0)+'px';
      pin.style.top=(p.y*world-y0)+'px';
    }
    report();
  }
  function move(dx,dy) {
    center.x=Math.max(.59, Math.min(.61, center.x+dx/size()));
    center.y=Math.max(.32, Math.min(.34, center.y+dy/size()));
    cancelAnimationFrame(pending);
    pending=requestAnimationFrame(paint);
  }
  function scale(delta,x=0,y=0) {
    const old=size();
    zoom=Math.max(minZoom,Math.min(18,zoom+delta));
    center.x+=x*(1/old-1/size());
    center.y+=y*(1/old-1/size());
    paint();
  }
  function select(id) {
    for(const el of [...pins,...rows]) el.classList.toggle('selected',el.dataset.id===id);
  }
  for(const pin of pins) {
    const id=pin.dataset.id, row=$('#s'+id);
    pin.onclick=e=>{
      e.preventDefault();
      select(id);
      row.scrollIntoView({block:'nearest'});
      row.querySelector('button').focus({preventScroll:true});
    };
    row.onclick=e=>{
      if(e.target.closest('form, dialog, [data-auth], .btn')) return;
      select(id);
      center={...points.get(pin)};
      zoom=16;
      paint();
      view.scrollIntoView({block:'nearest'});
    };
  }
  function filter() {
    const q=$('#query').value.toLowerCase().trim();
    let n=0;
    for(const row of rows) {
      row.hidden=!row.dataset.name.toLowerCase().includes(q) ||
                 ($('#only').checked && row.classList.contains('offline'));
      const pin=$('.p'+row.dataset.id);
      if(pin) pin.hidden=row.hidden;
      if(!row.hidden) n++;
    }
    $('#amount').textContent=n;
    $('#empty').hidden=!!n;
    select('');
    fit();
  }
  $('#query').oninput=$('#only').onchange=filter;
  document.querySelectorAll('[data-zoom]').forEach(b=>{
    b.onclick=()=>Number(b.dataset.zoom) ? scale(Number(b.dataset.zoom)) : fit();
  });
  let drag;
  view.onpointerdown=e=>{
    if(!e.isPrimary || e.button!==0 || e.target.closest('.pin')) return;
    view.setPointerCapture(e.pointerId);
    drag={x:e.clientX,y:e.clientY,id:e.pointerId};
  };
  view.onpointermove=e=>{
    if(drag?.id!==e.pointerId) return;
    move(drag.x-e.clientX,drag.y-e.clientY);
    drag.x=e.clientX;drag.y=e.clientY;
  };
  view.onlostpointercapture=()=>{drag=null;};
  view.addEventListener('wheel',e=>{
    if(e.ctrlKey) return;
    e.preventDefault();
    const rect=view.getBoundingClientRect();
    scale(-Math.sign(e.deltaY)*0.5,e.clientX-rect.left-rect.width/2,e.clientY-rect.top-rect.height/2);
  },{passive:false});
  view.onkeydown=e=>{
    const shifts={ArrowUp:[0,-70],ArrowDown:[0,70],ArrowLeft:[-70,0],ArrowRight:[70,0]};
    if(shifts[e.key]) move(...shifts[e.key]);
    else if(['+','=','-'].includes(e.key)) scale(e.key==='-'?-1:1);
    else if(e.key==='Home') fit();
    else return;
    e.preventDefault();
  };
  window.addEventListener('online',()=>{
    for(const img of images.values()) img.remove();
    images.clear();
    paint();
  });
  new ResizeObserver(fit).observe(view);
  fit();
}
for (const form of document.querySelectorAll('form')) {
  const pw = form.querySelector('[name=password]');
  const confirm = form.querySelector('[name=confirm]');
  if (!pw || !confirm) continue;
  function validate() {
    const checked = !confirm.matches(':disabled');
    const invalid = pw.value && (!pw.value.trim() || Array.from(pw.value).length < 10 ||
                                  new TextEncoder().encode(pw.value).length > 72);
    pw.setCustomValidity(checked && invalid ? 'От 10 символов, до 72 байт UTF-8.' : '');
    confirm.setCustomValidity(checked && confirm.value !== pw.value ? 'Пароли не совпадают.' : '');
  }
  form.addEventListener('input', validate);
  form.addEventListener('validate-mode', validate);
}

for(const meter of document.querySelectorAll('.meter')) {
  const started=Date.now()-Number(meter.dataset.seconds)*1000;
  function tick() {
    const seconds=Math.max(0,Math.floor((Date.now()-started)/1000));
    const clock=[Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60];
    meter.querySelector('[data-clock]').textContent=clock.map(x=>String(x).padStart(2,'0')).join(':');
    meter.querySelector('[data-price]').textContent=50*Math.max(1,Math.ceil(seconds/3600))+' ₽';
    meter.querySelector('[data-level]').textContent=Math.max(0,Number(meter.dataset.initial)-Math.floor(seconds/300))+'%';
  }
  tick();
  setInterval(tick,1000);
}
