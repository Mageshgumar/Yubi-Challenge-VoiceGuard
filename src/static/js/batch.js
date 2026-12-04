document.addEventListener("DOMContentLoaded",function(){
  var file=document.getElementById("batchFile"),form=document.getElementById("batchForm"),output=document.getElementById("batchResults");
  var sampleButton=document.getElementById("loadSampleFile"),preview=document.getElementById("batchPreview");
  var previewSummary=document.getElementById("previewSummary"),previewContent=document.getElementById("previewContent");
  var button=document.getElementById("batchSubmit"),selectedFile=null,maxPreviewBytes=65536;
  function showPreview(upload){
    selectedFile=upload;
    document.getElementById("fileName").textContent=upload.name;
    preview.hidden=false;
    previewSummary.textContent=upload.name;
    previewContent.textContent="Reading preview…";
    output.innerHTML='<div class="empty-state">Preview ready. Select “Upload &amp; process” to audit these records.</div>';
    var reader=new FileReader();
    reader.onload=function(){
      var text=String(reader.result||""),truncated=upload.size>maxPreviewBytes;
      if(upload.name.toLowerCase().endsWith(".json")&&!truncated){
        try{
          var parsed=JSON.parse(text),records=Array.isArray(parsed)?parsed:parsed.calls;
          if(Array.isArray(records))previewSummary.textContent=upload.name+" · "+records.length+" call records";
          previewContent.textContent=JSON.stringify(parsed,null,2);
          return;
        }catch(error){}
      }
      previewSummary.textContent=upload.name+" · "+Math.ceil(upload.size/1024)+" KB"+(truncated?" · showing first 64 KB":"");
      previewContent.textContent=text+(truncated?"\n… preview truncated; the complete file will be uploaded.":"");
    };
    reader.onerror=function(){previewContent.textContent="Could not read this file for preview.";};
    reader.readAsText(upload.slice(0,maxPreviewBytes));
  }
  file.addEventListener("change",function(){
    if(file.files.length)showPreview(file.files[0]);
    else{selectedFile=null;preview.hidden=true;document.getElementById("fileName").textContent="or choose a CSV/JSON file";}
  });
  sampleButton.addEventListener("click",function(){
    sampleButton.disabled=true;
    sampleButton.textContent="Loading sample…";
    fetch("/sample-customer-records.json").then(function(response){
      if(!response.ok)throw new Error("Unable to load the sample customer file.");
      return response.text();
    }).then(function(text){
      showPreview(new File([text],"sample_customer_records.json",{type:"application/json"}));
    }).catch(function(error){
      output.innerHTML='<div class="alert alert-danger">'+vgEscape(error.message)+'</div>';
    }).finally(function(){
      sampleButton.disabled=false;
      sampleButton.textContent="Load sample customer file";
    });
  });
  function showResult(result){
    var rows=[["TOTAL RECORDS",result.total],["PROCESSED",result.processed],["PROCESSING TIME",result.processing_time_seconds+" s"],["AVERAGE PER CALL",result.average_seconds_per_call+" s"],["SAFE",result.safe],["VIOLATIONS",result.violations],["NEEDS REVIEW",result.needs_review],["PROCESSING FAILURES",result.failure_count]];
    var details=result.failures.length?'<div class="alert alert-warning mt-3 mb-0"><b>Record failures</b><pre class="mb-0 mt-2">'+vgEscape(JSON.stringify(result.failures,null,2))+'</pre>'+(result.failures_truncated?'<p class="mb-0 mt-2">Showing the first 100 failure details.</p>':'')+'</div>':'<div class="helper-text">Audited records are saved to call history and the dashboard.</div>';
    output.innerHTML='<div class="report-metrics">'+rows.map(function(row){return '<div class="batch-stat"><span>'+vgEscape(row[0])+'</span><b>'+vgEscape(row[1])+'</b></div>';}).join("")+'</div>'+details;
  }
  function poll(jobId){
    fetch("/api/batch/"+encodeURIComponent(jobId)).then(function(response){
      return response.json().then(function(data){
        if(!response.ok)throw new Error(data.error||"Unable to check batch status");
        return data;
      });
    }).then(function(data){
      if(data.status==="finished"){
        showResult(data.result);
        button.disabled=false;
        button.textContent="Upload & process";
      }else if(data.status==="failed"){
        throw new Error(data.error||"Batch processing failed");
      }else{
        button.textContent=data.status==="started"?"Auditing batch…":"Queued for audit…";
        window.setTimeout(function(){poll(jobId);},1500);
      }
    }).catch(function(error){
      output.innerHTML='<div class="alert alert-danger">'+vgEscape(error.message)+'</div>';
      button.disabled=false;
      button.textContent="Upload & process";
    });
  }
  form.addEventListener("submit",function(event){
    event.preventDefault();if(!selectedFile){output.innerHTML='<div class="alert alert-warning">Choose a file or load the sample file first.</div>';return;}
    var data=new FormData();data.append("file",selectedFile,selectedFile.name);button.disabled=true;button.textContent="Uploading…";
    fetch("/api/batch",{method:"POST",body:data}).then(function(response){
      return response.json().then(function(body){if(!response.ok)throw new Error(body.error||"Batch failed");return body;});
    }).then(function(result){
      if(result.job_id){
        button.textContent="Queued for audit…";
        poll(result.job_id);
      }else{
        showResult(result);
        button.disabled=false;
        button.textContent="Upload & process";
      }
    }).catch(function(error){
      output.innerHTML='<div class="alert alert-danger">'+vgEscape(error.message)+'</div>';
      button.disabled=false;
      button.textContent="Upload & process";
    });
  });
});
