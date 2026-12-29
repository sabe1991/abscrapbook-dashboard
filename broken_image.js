// 記事の画像を読めなかったカードから、画像の場所を取り除いて小さく詰める(サイトのアイコンだけの大きな余白になるため)。
// 画像が読めるかは、ブラウザが読みに行くまで分からない。Streamlitが要素を別の記事に使い回しても残らないよう、
// 要素に印を付けず、読めなかった画像のURLを名指しするCSSを足す。
(function () {
  var win = window.parent, doc = win.document;
  if (win.__sbImageCleanup) { try { win.__sbImageCleanup(); } catch (e) {} }
  var failed = win.__sbFailedImages = win.__sbFailedImages || {};
  var style = doc.createElement('style');
  doc.head.appendChild(style);
  function render() {
    style.textContent = Object.keys(failed).map(function (src) {
      var img = 'img[src="' + win.CSS.escape(src) + '"]';
      // sb-f1・sb-f2は、画像が無いときの段数(app.pyのcard_html)。
      return '.sb-pic:has(' + img + ') { display: none; }\n' +
        '.st-key-wall > :has(.sb-f1 .sb-pic ' + img + ') { grid-row: span 1; }\n' +
        '.st-key-wall > :has(.sb-f2 .sb-pic ' + img + ') { grid-row: span 2; }\n' +
        '.sb-f1:has(.sb-pic ' + img + ') .sb-text { -webkit-line-clamp: 1; }';
    }).join('\n');
  }
  function fail(src) { if (src && !failed[src]) { failed[src] = true; render(); } }
  function onError(e) {
    var el = e.target;
    if (el && el.matches && el.matches('.sb-pic img')) { fail(el.getAttribute('src')); }
  }
  doc.addEventListener('error', onError, true);
  win.__sbImageCleanup = function () { doc.removeEventListener('error', onError, true); style.remove(); };
  render();
  // これが動く前に失敗していた分は、もう一度読んで確かめる(大きさの無いSVGなどを失敗と取り違えないため)。
  Array.prototype.forEach.call(doc.querySelectorAll('.sb-pic img'), function (el) {
    if (!el.complete || el.naturalWidth > 0 || !el.currentSrc) { return; }
    var src = el.getAttribute('src'), probe = new win.Image();
    probe.referrerPolicy = 'no-referrer';
    probe.onerror = function () { fail(src); };
    probe.src = src;
  });
})();
