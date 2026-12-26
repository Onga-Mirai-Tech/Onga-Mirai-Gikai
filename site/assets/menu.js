/* ヘッダーの「メニュー」（2026-12-26）。
 *
 * 開け閉めは HTML の <details> がするので、このファイルが動かなくてもメニューは使える。
 * ここでは、外側を押したとき・Esc を押したとき・項目を選んだときに閉じるだけ。
 * 何も保存しない。
 */
(function () {
  "use strict";
  var menu = document.getElementById("site-menu");
  if (!menu) return;

  document.addEventListener("click", function (e) {
    if (!menu.open) return;
    if (!menu.contains(e.target) || e.target.closest("nav a")) menu.open = false;
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape" || !menu.open) return;
    menu.open = false;
    menu.querySelector("summary").focus();
  });
  // Tab で最後の項目を過ぎたら閉じる（本文に重なったまま残さない）
  menu.addEventListener("focusout", function (e) {
    if (e.relatedTarget && !menu.contains(e.relatedTarget)) menu.open = false;
  });
})();
