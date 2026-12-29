// StreamlitにはPython側から画面のスクロール位置を動かすAPIが無いため、高さ0のiframe
// (components.html)を挿し込み、その中から親ドキュメント(=アプリ本体。srcdocのiframeなので
// 同一オリジンとして触れる)を操作している。
// seq はページ送りのたびに変わる使い捨ての値。これが無いと生成HTMLが前回と同一になり、
// Streamlitがiframeを作り直さないため、2回続けてページ送りしたときに2回目が効かない。
(function () {
  var seq = __SEQ__;
  var parentWin = window.parent;
  var doc = parentWin.document;
  var tries = 0;
  function scrollToListTop() {
    var anchor = doc.querySelector(".sb-list-top");
    if (!anchor) {
      // 描画が終わる前に走ることがあるので、見つかるまで少し待って繰り返す。
      if (tries++ < 40) { parentWin.setTimeout(scrollToListTop, 50); }
      return;
    }
    // 表紙の上段としおりの行は、画面の幅によって上部に固定表示(sticky)される。
    // 固定されているものの高さのぶん手前で止めないと、一覧の先頭が隠れてしまう。
    var offset = 0;
    [".st-key-cover_top", ".st-key-cover_tabs"].forEach(function (selector) {
      var part = doc.querySelector(selector);
      if (part && parentWin.getComputedStyle(part.parentElement).position === "sticky") {
        offset += part.getBoundingClientRect().height;
      }
    });
    // スクロールしている器はwindowではなくStreamlitの本文領域なので、
    // アンカーから遡って実際にスクロールできる祖先を探す。
    var box = anchor.parentElement;
    while (box && box !== doc.body) {
      var style = parentWin.getComputedStyle(box);
      if (/(auto|scroll)/.test(style.overflowY) && box.scrollHeight > box.clientHeight) { break; }
      box = box.parentElement;
    }
    if (box && box !== doc.body) {
      var top = anchor.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - offset;
      box.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
    } else {
      var y = anchor.getBoundingClientRect().top + parentWin.scrollY - offset;
      parentWin.scrollTo({ top: Math.max(0, y), behavior: "smooth" });
    }
  }
  scrollToListTop();
})();
