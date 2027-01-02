/* 日付が過ぎたお知らせを隠す（2027-01-02）。
 *
 * 静的なページなので、公開したあとに日が過ぎても中身は変わらない。終わった議会日程や
 * 意見募集が残らないよう、表示だけを日本時間の日付で切り替える。
 *   data-until="2027-01-15" … その日まで表示する
 *   data-from="2027-01-16"  … その日から表示する
 * 動かないときも日付は読める。何も保存せず、どこにも送らない。
 */
(function () {
  "use strict";
  var today = new Date(Date.now() + 9 * 3600 * 1000).toISOString().slice(0, 10);
  document.querySelectorAll("[data-until]").forEach(function (el) {
    if (today > el.dataset.until) el.hidden = true;
  });
  document.querySelectorAll("[data-from]").forEach(function (el) {
    el.hidden = today < el.dataset.from;
  });
})();
