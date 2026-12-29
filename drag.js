// 記事のカード(行)を上のしおりへドラッグして移動し、下のゴミ箱へドラッグして削除する。Streamlitにはドラッグの部品が無いため、
// 親ドキュメントで操作を受け取り、結果を隠し入力欄(drag_move)に書き込んでPython側へ渡す。
// 書き込み用トークンはブラウザに渡らず、送信はいつもどおりサーバー側のdo_move・do_deleteが行う。
// iframeが作り直されたときに二重に反応しないよう、前回の登録を外してから付け直す。
(function () {
  var win = window.parent, doc = win.document, root = doc.documentElement;
  if (win.__sbDragCleanup) { try { win.__sbDragCleanup(); } catch (e) {} }
  var item = null, ghost = null, seq = 0;
  // Streamlitの画面は英語(lang="en")扱いなので、読み上げのために日本語と示す。
  root.lang = 'ja';
  // 見えない受け渡し用の欄とこのiframeには、Tabキーで止まらないようにする。
  var sink = doc.querySelector('.st-key-drag_move input');
  if (sink) { sink.tabIndex = -1; sink.setAttribute('aria-hidden', 'true'); }
  if (window.frameElement) { window.frameElement.tabIndex = -1; }
  var ITEM = '[class*="st-key-card"], [class*="st-key-row_"]';
  function closest(target, selector) { return target && target.closest ? target.closest(selector) : null; }
  function tabs() { return Array.prototype.slice.call(doc.querySelectorAll('.st-key-cover_tabs [data-baseweb="radio"]')); }
  // しおりの隙間や切れ込みの上でも、すぐ隣(6pxまで)のしおりに落とせるようにする。
  function tabAt(e) {
    if (!closest(e.target, '.st-key-cover_tabs')) { return null; }
    return tabs().filter(function (t) {
      var b = t.getBoundingClientRect(), m = 6;
      return t.classList.contains('sb-droppable') && e.clientX >= b.left - m && e.clientX <= b.right &&
        e.clientY >= b.top - m && e.clientY <= b.bottom + m;
    })[0] || null;
  }
  // ゴミ箱はドラッグ中だけ画面の下に出す(theme.css)。しおりと離し、移動のつもりで消さないようにする。
  var trash = doc.createElement('div');
  trash.className = 'sb-trash'; trash.setAttribute('aria-hidden', 'true');
  trash.innerHTML = '<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"/></svg><span>ゴミ箱</span>';
  doc.body.appendChild(trash);
  function targetAt(e) { return closest(e.target, '.sb-trash') || tabAt(e); }
  function mark(target) { tabs().concat(trash).forEach(function (t) { t.classList.toggle('sb-over', t === target); }); }
  function articleId(el) { var m = /st-key-(?:card\d|row)_(\d+)/.exec(el.className); return m && m[1]; }
  function makeGhost(el) {
    var wrap = doc.createElement('div'), chip = doc.createElement('div'), name = doc.createElement('span');
    wrap.className = 'sb-ghost'; chip.className = 'sb-ghost-chip';
    // 読み込めている画像だけを使い、無ければサイトのアイコンにする。
    var img = Array.prototype.slice.call(el.querySelectorAll('.sb-pic img, .sb-slot img, .sb-meta img'))
      .filter(function (i) { return i.complete && i.naturalWidth > 0; })[0];
    if (img) {
      var small = img.cloneNode(); small.removeAttribute('loading');
      if (img.closest('.sb-meta')) { small.className = 'sb-ghost-icon'; }
      chip.appendChild(small);
    }
    var title = el.querySelector('.sb-title, .sb-name');
    name.textContent = title ? title.textContent : '';
    chip.appendChild(name); wrap.appendChild(chip); doc.body.appendChild(wrap);
    return wrap;
  }
  function onDown(e) {
    var el = closest(e.target, ITEM);
    // 入力欄やボタンの上から始めた操作は、ドラッグにしない。
    if (el) { el.draggable = !closest(e.target, 'button, input, [data-baseweb="select"]'); }
  }
  function onStart(e) {
    var el = closest(e.target, ITEM);
    if (!el || !articleId(el)) { return; }
    item = el;
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', articleId(el));
    // カードのままだと大きくてしおりが隠れるので、小さな札に替える。札の左上の余白の角を
    // ポインタに合わせ、札がポインタの右下に来るようにする(狙う場所を隠さないため)。
    ghost = makeGhost(el);
    e.dataTransfer.setDragImage(ghost, 0, 0);
    // dragstartの最中に見た目を変えるとChromeがドラッグを取り消すことがあるので、一拍おく。
    win.setTimeout(function () {
      if (!item) { return; }
      root.classList.add('sb-dragging'); item.classList.add('sb-dragged');
      // 「すべて」(先頭)と、いま開いているフォルダには落とせない。
      tabs().forEach(function (t, i) { t.classList.toggle('sb-droppable', i > 0 && !t.querySelector('input').checked); });
    }, 0);
  }
  function onOver(e) {
    if (!item) { return; }
    var target = targetAt(e); mark(target);
    if (target) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; }
  }
  function finish() {
    if (ghost) { ghost.remove(); ghost = null; }
    root.classList.remove('sb-dragging');
    if (item) { item.classList.remove('sb-dragged'); item.draggable = false; }
    tabs().concat(trash).forEach(function (t) { t.classList.remove('sb-over', 'sb-droppable'); });
    item = null;
  }
  function onDrop(e) {
    if (!item) { return; }
    var target = targetAt(e), id = articleId(item), place = target === trash ? 'trash' : tabs().indexOf(target);
    if (target) { e.preventDefault(); }
    finish();
    var input = doc.querySelector('.st-key-drag_move input');
    if (!target || !input) { return; }
    // 送信中に続けて落とすと、途中の値はPython側へ届かない。直近30秒の分をまとめて書き、処理済みは向こうで飛ばす。
    seq = Math.max(seq + 1, Date.now());
    var drops = (win.__sbDrops || []).filter(function (d) { return d.seq > Date.now() - 30000; });
    drops.push({ seq: seq, text: id + ':' + place + ':' + seq });
    win.__sbDrops = drops;
    // Reactに変更として気づかせるため、標準のsetterで書いてからinputイベントを送る。
    Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, 'value').set.call(input, drops.map(function (d) { return d.text; }).join(','));
    input.dispatchEvent(new win.Event('input', { bubbles: true }));
    // st.text_inputは、欄からフォーカスが外れたときに値を確定してPython側へ送る。
    win.setTimeout(function () { input.dispatchEvent(new win.FocusEvent('focusout', { bubbles: true })); }, 50);
  }
  var events = [['pointerdown', onDown], ['dragstart', onStart], ['dragover', onOver], ['drop', onDrop], ['dragend', finish]];
  events.forEach(function (x) { doc.addEventListener(x[0], x[1], true); });
  win.__sbDragCleanup = function () { finish(); trash.remove(); events.forEach(function (x) { doc.removeEventListener(x[0], x[1], true); }); };
})();
