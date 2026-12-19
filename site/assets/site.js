// Copy buttons and the demo replay. The page works without this file.
(function () {
  var done = {ko: "복사됨", "zh-CN": "已复制", ja: "コピーしました", ru: "Скопировано", th: "คัดลอกแล้ว"}[document.documentElement.lang] || "Copied";
  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var target = document.getElementById(btn.getAttribute("data-copy"));
      if (!target || !navigator.clipboard) return;
      var label = btn.textContent;
      navigator.clipboard.writeText(target.innerText.trim()).then(function () {
        btn.textContent = done;
        btn.setAttribute("data-done", "");
        setTimeout(function () { btn.textContent = label; btn.removeAttribute("data-done"); }, 1600);
      }).catch(function () {});
    });
  });

  var term = document.querySelector(".term");
  var replay = document.querySelector(".replay");
  if (term && replay) {
    replay.hidden = false;
    replay.addEventListener("click", function () {
      term.classList.remove("play");
      void term.offsetWidth;
      term.classList.add("play");
    });
  }
})();
