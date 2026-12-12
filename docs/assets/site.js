document.querySelectorAll('[data-copy]').forEach((button) => {
  button.addEventListener('click', async () => {
    const source = document.getElementById(button.dataset.copy);
    if (!source) return;
    const original = button.textContent;
    const ru = document.documentElement.lang === 'ru';
    try {
      await navigator.clipboard.writeText(source.textContent.trim());
      button.textContent = ru ? 'Скопировано ✓' : 'Copied ✓';
    } catch {
      button.textContent = ru ? 'Выделите и скопируйте текст' : 'Select and copy the text';
    }
    window.setTimeout(() => { button.textContent = original; }, 2500);
  });
});

document.querySelectorAll('.gallery').forEach(gallery => {
  const slides = [...gallery.querySelectorAll('figure')];
  const links = [...gallery.querySelectorAll('[data-target]')];
  const pager = gallery.querySelector('.pager');
  const deck = gallery.querySelector('.slides');
  if (slides.length < 2 || links.length !== slides.length) return;
  let index = 0;
  let start;
  function show(n, updateURL = true) {
    index = (n + slides.length) % slides.length;
    slides.forEach((slide, i) => {
      slide.hidden = i !== index;
      if (i === index) links[i].setAttribute('aria-current', 'true');
      else links[i].removeAttribute('aria-current');
    });
    pager.querySelector('output').textContent = (index + 1) + ' / ' + slides.length;
    if (updateURL) history.replaceState(null, '', '#' + slides[index].id);
  }
  function followHash() {
    const n = slides.findIndex(slide => '#' + slide.id === location.hash);
    if (n >= 0) {
      show(n, false);
      gallery.scrollIntoView({block: 'start'});
    } else if (location.hash === '#interface' || !location.hash) show(0, false);
  }
  links.forEach((link, n) => link.addEventListener('click', event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    show(n);
  }));
  pager.hidden = false;
  pager.querySelectorAll('button').forEach(button => button.addEventListener('click',
    () => show(index + Number(button.dataset.step))));
  gallery.addEventListener('keydown', event => {
    if (event.metaKey || event.altKey || event.ctrlKey) return;
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    show(index + (event.key === 'ArrowLeft' ? -1 : 1));
    links[index].focus({preventScroll: true});
  });
  deck.addEventListener('touchstart', event => {
    start = event.touches.length === 1 ? event.touches[0] : null;
  }, {passive: true});
  deck.addEventListener('touchcancel', () => {start = null;});
  deck.addEventListener('touchend', event => {
    if (!start || event.touches.length) return;
    const dx = event.changedTouches[0].clientX - start.clientX;
    const dy = event.changedTouches[0].clientY - start.clientY;
    if (Math.abs(dx) > Math.max(50, Math.abs(dy) * 1.6)) show(index + (dx > 0 ? -1 : 1));
    start = null;
  }, {passive: true});
  show(0, false);
  followHash();
  window.addEventListener('hashchange', followHash);
});
