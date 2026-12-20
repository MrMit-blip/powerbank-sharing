const $ = selector => document.querySelector(selector);
const auth = $('#auth');
if (auth) {
  function choose(mode, station) {
    const register = mode === 'register';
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
document.querySelectorAll('.rotate').forEach(button => {
  button.onclick = () => confirm(button.getAttribute('aria-label')+'? Старый токен перестанет действовать.');
});
if ($('.city')) {
  const view = $('.viewport'), canvas = $('.canvas');
  const rows = [...document.querySelectorAll('.station')];
  let zoom = 0;
  function select(id) {
    document.querySelectorAll('[data-id]').forEach(el => el.classList.toggle('selected', el.dataset.id===id));
  }
  function center(pin) {
    view.scrollTo({left:pin.offsetLeft-view.clientWidth/2,top:pin.offsetTop-view.clientHeight/2});
  }
  for(const row of rows) {
    const id = row.dataset.id, pin = $('.p'+id);
    pin.onclick = e => {
      e.preventDefault();
      select(id);
      row.scrollIntoView({block:'nearest'});
      row.querySelector('button').focus({preventScroll:true});
    };
    row.onclick = e => {
      if(e.target.closest('form, [data-auth], .btn')) return;
      select(id);
      center(pin);
      view.scrollIntoView({block:'nearest'});
    };
  }
  function filter() {
    const q = $('#query').value.toLowerCase().trim();
    let n=0;
    for(const row of rows) {
      row.hidden = !row.dataset.name.toLowerCase().includes(q) ||
                   ($('#only').checked && row.classList.contains('offline'));
      $('.p'+row.dataset.id).hidden = row.hidden;
      if(!row.hidden) n++;
    }
    $('#amount').textContent=n;
    $('#empty').hidden=!!n;
    select('');
    if(n===1) center($('.pin:not([hidden])'));
  }
  $('#query').oninput = $('#only').onchange = filter;
  document.querySelectorAll('[data-zoom]').forEach(b => {
    b.onclick = () => {
      const step=Number(b.dataset.zoom);
      const x=(view.scrollLeft+view.clientWidth/2)/canvas.offsetWidth;
      const y=(view.scrollTop+view.clientHeight/2)/canvas.offsetHeight;
      zoom=step ? Math.max(0,Math.min(3,zoom+step)) : 0;
      canvas.dataset.scale=zoom;
      const selected=$('.pin.selected');
      if(selected) center(selected);
      else view.scrollTo(x*canvas.offsetWidth-view.clientWidth/2,y*canvas.offsetHeight-view.clientHeight/2);
    };
  });
}
