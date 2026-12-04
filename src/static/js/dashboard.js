document.addEventListener("DOMContentLoaded", function () {
  fetch("/api/dashboard").then(function (r) { return r.json(); }).then(function (data) {
    Object.keys(data.totals).forEach(function (key) {
      var target = document.querySelector('[data-metric="' + key + '"]');
      if (target) target.textContent = data.totals[key];
    });
    var tbody = document.getElementById("recentCalls");
    tbody.innerHTML = data.recent_calls.length ? data.recent_calls.map(function (call) {
      return '<tr><td><a class="call-id" href="/calls/' + encodeURIComponent(call.call_id) + '">' + vgEscape(call.call_id) +
        '</a></td><td>' + vgEscape(call.customer_id) + '</td><td>' + vgEscape(vgDate(call.started_at)) + '</td><td>' +
        vgMode(call.agent_mode) + '</td><td>' + vgStatus(call.audit_status) + '</td><td>' + call.violation_count +
        (call.max_severity ? " · " + vgSeverity(call.max_severity) : "") + '</td><td><a class="text-link" href="/calls/' +
        encodeURIComponent(call.call_id) + '">Details →</a></td></tr>';
    }).join("") : '<tr><td colspan="7" class="empty-state">No calls recorded yet. Start a test call to populate the dashboard.</td></tr>';
    if (typeof Chart === "undefined") return;
    var colors = ["#1b9a70", "#dc5b60", "#d9a13a"];
    new Chart(document.getElementById("statusChart"), {type:"doughnut",data:{labels:["Safe","Violation","Needs review"],datasets:[{data:[data.statuses.SAFE||0,data.statuses.VIOLATION||0,data.statuses.NEEDS_REVIEW||0],backgroundColor:colors,borderWidth:0,hoverOffset:4}]},options:{maintainAspectRatio:false,cutout:"70%",plugins:{legend:{position:"bottom",labels:{usePointStyle:true,boxWidth:7,padding:16,font:{size:10}}}}}});
    new Chart(document.getElementById("severityChart"), {type:"bar",data:{labels:["Critical","High","Medium","Low"],datasets:[{data:["CRITICAL","HIGH","MEDIUM","LOW"].map(function(k){return data.severities[k]||0;}),backgroundColor:["#d9575b","#e78965","#e2b34e","#a9b5c7"],borderRadius:5,borderSkipped:false}]},options:{maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{font:{size:9}}},y:{beginAtZero:true,ticks:{precision:0,font:{size:9}},grid:{color:"#eff1f5"}}}}});
    new Chart(document.getElementById("modeChart"), {type:"doughnut",data:{labels:["Normal","Faulty"],datasets:[{data:[data.modes.NORMAL||0,data.modes.FAULTY||0],backgroundColor:["#4c82ef","#e4a941"],borderWidth:0}]},options:{maintainAspectRatio:false,cutout:"70%",plugins:{legend:{position:"bottom",labels:{usePointStyle:true,boxWidth:7,padding:16,font:{size:10}}}}}});
    new Chart(document.getElementById("invariantChart"), {type:"bar",data:{labels:data.invariants.slice(0,6).map(function(x){return x.invariant_id;}),datasets:[{data:data.invariants.slice(0,6).map(function(x){return x.count;}),backgroundColor:"#6486eb",borderRadius:5}]},options:{indexAxis:"y",maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{beginAtZero:true,ticks:{precision:0,font:{size:9}},grid:{color:"#eff1f5"}},y:{grid:{display:false},ticks:{font:{size:9}}}}}});
  }).catch(function () {
    document.getElementById("recentCalls").innerHTML = '<tr><td colspan="7" class="empty-state">Unable to load dashboard data.</td></tr>';
  });
});
