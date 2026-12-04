document.addEventListener("DOMContentLoaded", function () {
  var button = document.getElementById("mobileMenu");
  if (button) button.addEventListener("click", function () {
    var sidebar = document.querySelector(".sidebar");
    if (sidebar) sidebar.classList.toggle("open");
  });
});

function vgEscape(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, function (char) {
    return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char];
  });
}
function vgDate(value) {
  if (!value) return "—";
  var date = new Date(value.replace(" ", "T") + (value.indexOf("Z") < 0 && !/[+-]\d\d:\d\d$/.test(value) ? "Z" : ""));
  return isNaN(date.getTime()) ? value : date.toLocaleString();
}
function vgStatus(status) {
  var key = String(status || "NEEDS_REVIEW").toLowerCase().replace("_", "-");
  return '<span class="status-chip status-' + key + '">' + vgEscape(status || "NEEDS_REVIEW") + "</span>";
}
function vgMode(mode) {
  return '<span class="mode-chip mode-' + vgEscape(String(mode || "").toLowerCase()) + '">' + vgEscape(mode) + "</span>";
}
function vgSeverity(severity) {
  return '<span class="severity-chip severity-' + vgEscape(String(severity || "LOW").toLowerCase()) + '">' + vgEscape(severity || "—") + "</span>";
}
