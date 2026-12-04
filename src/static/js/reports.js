document.addEventListener("DOMContentLoaded",function(){
  fetch("/api/dashboard").then(function(r){return r.json();}).then(function(data){
    var metrics=[["TOTAL CALLS",data.totals.total_calls],["NORMAL MODE",data.totals.normal_calls],["FAULTY MODE",data.totals.faulty_calls],["SAFE",data.totals.safe_calls],["VIOLATION CALLS",data.totals.violations],["CRITICAL FINDINGS",data.totals.critical_violations],["NEEDS REVIEW",data.totals.needs_review]];
    document.getElementById("reportMetrics").innerHTML=metrics.map(function(item){return '<div class="report-number"><small>'+vgEscape(item[0])+'</small><b>'+vgEscape(item[1])+'</b></div>';}).join("");
  });
});
