document.addEventListener("DOMContentLoaded", function () {
  var search = document.getElementById("callSearch"), mode = document.getElementById("modeFilter"), status = document.getElementById("statusFilter");
  var tbody = document.getElementById("callsTable"), loadMore = document.getElementById("loadMoreCalls");
  var cursor = null, hasMore = true, requestId = 0, searchTimer = null;
  function load(reset) {
    if (reset) {
      cursor = null;
      hasMore = true;
      tbody.innerHTML = "";
      loadMore.hidden = true;
    } else if (!hasMore) {
      return;
    }
    var currentRequest = ++requestId;
    var params = new URLSearchParams({search:search.value,mode:mode.value,status:status.value});
    if (cursor) params.set("cursor", cursor);
    loadMore.disabled = true;
    loadMore.textContent = "Loading…";
    fetch("/api/calls?" + params.toString()).then(function(response){
      return response.json().then(function(data){
        if(!response.ok)throw new Error(data.error||"Unable to load calls");
        return data;
      });
    }).then(function(data){
      if(currentRequest!==requestId)return;
      if (!Array.isArray(data.items)) throw new Error("Invalid call page response");
      var rows = data.items;
      if (rows.length) {
        tbody.insertAdjacentHTML("beforeend", rows.map(function(call){
          return '<tr><td><a class="call-id" href="/calls/'+encodeURIComponent(call.call_id)+'">'+vgEscape(call.call_id)+'</a></td><td>'+vgEscape(call.customer_id)+'</td><td>'+vgEscape(vgDate(call.started_at))+'</td><td>'+vgMode(call.agent_mode)+'</td><td>'+vgStatus(call.audit_status)+'</td><td>'+call.violation_count+(call.max_severity?' · '+vgSeverity(call.max_severity):'')+'</td><td><a class="text-link" href="/calls/'+encodeURIComponent(call.call_id)+'">Details →</a></td></tr>';
        }).join(""));
      } else if (reset) {
        tbody.innerHTML = '<tr><td colspan="7" class="empty-state">No matching calls found.</td></tr>';
      }
      cursor = data.next_cursor;
      hasMore = data.has_more;
      loadMore.hidden = !hasMore;
    }).catch(function(error){
      if(currentRequest===requestId)tbody.innerHTML='<tr><td colspan="7" class="empty-state">'+vgEscape(error.message)+'</td></tr>';
    }).finally(function(){
      if(currentRequest!==requestId)return;
      loadMore.disabled = false;
      loadMore.textContent = "Load more calls";
    });
  }
  search.addEventListener("input",function(){
    window.clearTimeout(searchTimer);
    searchTimer=window.setTimeout(function(){load(true);},250);
  });
  [mode,status].forEach(function(el){el.addEventListener("change",function(){load(true);});});
  loadMore.addEventListener("click",function(){load(false);});
  load(true);
});
