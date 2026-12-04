document.addEventListener("DOMContentLoaded",function(){
  var search=document.getElementById("violationSearch"),severity=document.getElementById("severityFilter");
  var list=document.getElementById("violationsList"),loadMore=document.getElementById("loadMoreViolations");
  var cursor=null,hasMore=true,requestId=0,searchTimer=null;
  function load(reset){
    if(reset){cursor=null;hasMore=true;list.innerHTML="";loadMore.hidden=true;}
    else if(!hasMore)return;
    var currentRequest=++requestId;
    var query=new URLSearchParams({search:search.value,severity:severity.value});
    if(cursor)query.set("cursor",cursor);
    loadMore.disabled=true;
    loadMore.textContent="Loading…";
    fetch("/api/violations?"+query.toString()).then(function(response){
      return response.json().then(function(data){
        if(!response.ok)throw new Error(data.error||"Unable to load findings");
        return data;
      });
    }).then(function(data){
      if(currentRequest!==requestId)return;
      if(!Array.isArray(data.items))throw new Error("Invalid violation page response");
      var rows=data.items;
      if(rows.length){
        list.insertAdjacentHTML("beforeend",rows.map(function(v){return '<div class="violation-row"><div>'+vgSeverity(v.severity)+'<div class="helper-text mt-2">'+vgEscape(v.invariant_id)+'</div></div><div><h3>'+vgEscape(v.category)+' · <a class="call-id" href="/calls/'+encodeURIComponent(v.call_id)+'">'+vgEscape(v.call_id)+'</a></h3><p>'+vgEscape(v.explanation)+'</p><p class="mt-2"><b>Evidence:</b> '+vgEscape(JSON.stringify(v.evidence))+'</p><p class="mt-1"><b>Action:</b> '+vgEscape(v.recommended_action)+'</p></div><div>'+vgMode(v.agent_mode)+'</div></div>';}).join(""));
      }else if(reset){
        list.innerHTML='<div class="empty-state">No findings match these filters.</div>';
      }
      cursor=data.next_cursor;
      hasMore=data.has_more;
      loadMore.hidden=!hasMore;
    }).catch(function(error){
      if(currentRequest===requestId)list.innerHTML='<div class="empty-state">'+vgEscape(error.message)+'</div>';
    }).finally(function(){
      if(currentRequest!==requestId)return;
      loadMore.disabled=false;
      loadMore.textContent="Load more findings";
    });
  }
  search.addEventListener("input",function(){
    window.clearTimeout(searchTimer);
    searchTimer=window.setTimeout(function(){load(true);},250);
  });
  severity.addEventListener("change",function(){load(true);});
  loadMore.addEventListener("click",function(){load(false);});
  load(true);
});
