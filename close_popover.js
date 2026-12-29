// 窓の外を押したのと同じ合図を送って、「⋯」の窓を閉じる(Python側から閉じる手段が無いため)。
(function () {
  var seq = __SEQ__, win = window.parent;
  ["pointerdown", "mousedown", "mouseup", "click"].forEach(function (type) {
    win.document.body.dispatchEvent(new win.MouseEvent(type, { bubbles: true }));
  });
})();
