document.addEventListener("DOMContentLoaded", function () {
  var activeCallStorageKey = "voiceguard.activeCallId";
  var selectedMode = "NORMAL", callId = null, currentMode = null;
  var setup = document.getElementById("setupForm"), active = document.getElementById("activeCall");
  var state = document.getElementById("callState"), scenarioWrap = document.getElementById("scenarioWrap");
  var input = document.getElementById("messageInput"), conversation = document.getElementById("conversation");
  var micButton = document.getElementById("micButton"), recorder = null, recordingStream = null;
  document.querySelectorAll('input[name="mode"]').forEach(function (radio) {
    radio.addEventListener("change", function () {
      selectedMode = radio.value;
      document.querySelectorAll(".mode-option").forEach(function (el) { el.classList.toggle("selected", el.dataset.modeOption === selectedMode); });
      scenarioWrap.classList.toggle("d-none", selectedMode !== "FAULTY");
    });
  });
  function bubble(role, text) {
    var empty = conversation.querySelector(".conversation-empty");
    if (empty) empty.remove();
    var item = document.createElement("div");
    item.className = "chat-message " + role;
    item.innerHTML = '<span class="chat-bubble">' + vgEscape(text) + '</span><span class="chat-meta">' + (role === "user" ? "YOU" : "VOICEGUARD AGENT") + "</span>";
    conversation.appendChild(item);
    conversation.scrollTop = conversation.scrollHeight;
  }
  function showCall(call, messages) {
    callId = call.call_id;
    currentMode = call.agent_mode || call.mode;
    document.getElementById("activeCallId").textContent = callId;
    document.getElementById("activeMode").textContent = currentMode;
    document.getElementById("activeMode").className = currentMode === "FAULTY" ? "mode-chip mode-faulty" : "mode-chip mode-normal";
    setup.classList.add("d-none");
    active.classList.remove("d-none");
    document.getElementById("auditSummary").classList.add("d-none");
    state.textContent = "CALL IN PROGRESS";
    state.className = "status-chip status-safe";
    conversation.textContent = "";
    (messages || []).forEach(function (message) {
      if (message.role === "user" || message.role === "assistant") {
        bubble(message.role, message.content);
      }
    });
    clearWarning();
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      document.getElementById("speechSupport").textContent = "Microphone recording isn't supported here; use text input.";
      micButton.disabled = true;
    } else {
      document.getElementById("speechSupport").textContent = "Tap the mic to record, then tap again to transcribe with Gemini.";
      micButton.disabled = false;
    }
  }
  function restoreCall() {
    var savedCallId = window.sessionStorage.getItem(activeCallStorageKey);
    if (!savedCallId) {
      setup.classList.remove("d-none");
      return;
    }
    callId = savedCallId;
    setup.classList.add("d-none");
    active.classList.remove("d-none");
    document.getElementById("activeCallId").textContent = savedCallId;
    state.textContent = "RESTORING CALL";
    state.className = "status-chip muted";
    fetch("/api/calls/" + encodeURIComponent(savedCallId)).then(function (response) {
      return response.json().then(function (data) {
        if (response.status === 404) {
          window.sessionStorage.removeItem(activeCallStorageKey);
          return null;
        }
        if (!response.ok) throw new Error(data.error || "Unable to restore call");
        return data;
      });
    }).then(function (data) {
      if (!data || data.conversation_status !== "ACTIVE") {
        window.sessionStorage.removeItem(activeCallStorageKey);
        callId = null;
        active.classList.add("d-none");
        setup.classList.remove("d-none");
        state.textContent = "NOT CONNECTED";
        state.className = "status-chip muted";
        return;
      }
      showCall(data, data.messages);
    }).catch(function (error) {
      active.classList.remove("d-none");
      state.textContent = "RESTORE FAILED";
      state.className = "status-chip muted";
      document.getElementById("sendMessage").disabled = true;
      input.disabled = true;
      micButton.disabled = true;
      showWarning("Unable to restore this call: " + error.message + ". Refresh to retry.");
    });
  }
  function speak(text) {
    if (!("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    var utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "en-IN";
    window.speechSynthesis.speak(utterance);
  }
  document.getElementById("startCall").addEventListener("click", function () {
    var button = this;
    button.disabled = true;
    fetch("/api/calls", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
      customer_id:document.getElementById("customerSelect").value,
      mode:selectedMode,
      scenario:document.getElementById("scenarioSelect").value
    })}).then(function(r){return r.json().then(function(data){if(!r.ok)throw new Error(data.error||"Could not start call");return data;});}).then(function(data){
      window.sessionStorage.setItem(activeCallStorageKey, data.call_id);
      showCall(data, []);
    }).catch(function(error){alert(error.message);}).finally(function(){button.disabled=false;});
  });
  function showWarning(text) {
    var warning=document.getElementById("speechWarning");warning.textContent=text;warning.classList.remove("d-none");
  }
  function clearWarning() {
    var warning=document.getElementById("speechWarning");warning.textContent="";warning.classList.add("d-none");
  }
  function resetMicButton() {
    micButton.disabled=false;
    micButton.classList.remove("listening");
    micButton.innerHTML='<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"></rect><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3m-4 0h8"></path></svg>';
    micButton.title="Start voice recording";
    micButton.setAttribute("aria-label","Start voice recording");
  }
  function releaseRecordingStream() {
    if(recordingStream){
      recordingStream.getTracks().forEach(function(track){track.stop();});
      recordingStream=null;
    }
  }
  function transcribeRecording(blob) {
    if(!blob.size){document.getElementById("speechSupport").textContent="Text fallback is always available.";showWarning("No audio was recorded. Try the microphone again.");return;}
    var formData=new FormData(),mimeType=blob.type||"audio/webm";
    var extension=mimeType.indexOf("ogg")>=0?"ogg":mimeType.indexOf("mp4")>=0?"mp4":"webm";
    formData.append("audio",blob,"speech."+extension);
    document.getElementById("speechSupport").textContent="Transcribing with Gemini…";
    fetch("/api/transcribe",{method:"POST",body:formData})
      .then(function(r){return r.json().then(function(data){if(!r.ok)throw new Error(data.error||"Speech transcription failed");return data;});})
      .then(function(data){if(!data.transcript)throw new Error("Gemini returned an empty transcript.");input.value=data.transcript;send();})
      .catch(function(error){showWarning(error.message);})
      .finally(function(){document.getElementById("speechSupport").textContent="Text fallback is always available.";});
  }
  function startRecording() {
    clearWarning();
    navigator.mediaDevices.getUserMedia({audio:true}).then(function(stream){
      recordingStream=stream;
      var options={},MediaRecorderConstructor=window.MediaRecorder;
      if(MediaRecorderConstructor.isTypeSupported("audio/webm;codecs=opus"))options.mimeType="audio/webm;codecs=opus";
      else if(MediaRecorderConstructor.isTypeSupported("audio/webm"))options.mimeType="audio/webm";
      else if(MediaRecorderConstructor.isTypeSupported("audio/mp4"))options.mimeType="audio/mp4";
      var activeRecorder,recordingFailed=false,chunks=[];
      try{
        activeRecorder=Object.keys(options).length?new MediaRecorderConstructor(stream,options):new MediaRecorderConstructor(stream);
        activeRecorder.ondataavailable=function(event){if(event.data&&event.data.size)chunks.push(event.data);};
        activeRecorder.onerror=function(){recordingFailed=true;showWarning("Microphone recording failed. Check microphone permissions and try again.");};
        activeRecorder.onstop=function(){
          var blob=new Blob(chunks,{type:activeRecorder.mimeType||"audio/webm"});
          releaseRecordingStream();
          recorder=null;
          resetMicButton();
          if(!recordingFailed)transcribeRecording(blob);
          else document.getElementById("speechSupport").textContent="Text fallback is always available.";
        };
        recorder=activeRecorder;
        activeRecorder.start();
        micButton.classList.add("listening");
        micButton.innerHTML='<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"></rect></svg>';
        micButton.title="Stop recording and transcribe";
        micButton.setAttribute("aria-label","Stop recording and transcribe");
        document.getElementById("speechSupport").textContent="Recording… tap the stop button when finished. Audio is sent to Gemini.";
      }catch(error){
        releaseRecordingStream();recorder=null;resetMicButton();
        showWarning("Could not start microphone recording. Check microphone permissions and try again.");
      }
    }).catch(function(error){
      showWarning(error.name==="NotAllowedError"?"Microphone permission was denied. Allow microphone access in your browser and retry.":"Could not access the microphone. Check its connection and browser permissions.");
    });
  }
  function discardRecording() {
    if(recorder){
      var activeRecorder=recorder;
      recorder=null;
      activeRecorder.onstop=null;
      if(activeRecorder.state==="recording")activeRecorder.stop();
    }
    releaseRecordingStream();
    resetMicButton();
  }
  function send() {
    var text=input.value.trim();if(!text||!callId)return;
    input.value="";bubble("user",text);
    document.getElementById("sendMessage").disabled=true;
    fetch("/api/calls/"+encodeURIComponent(callId)+"/messages",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:text})})
      .then(function(r){return r.json().then(function(data){if(!r.ok)throw new Error(data.error||"Message failed");return data;});})
      .then(function(data){bubble("assistant",data.response);speak(data.response);state.textContent="AUDIT · "+data.audit_status;state.className="status-chip status-"+data.audit_status.toLowerCase().replace("_","-");})
      .catch(function(error){bubble("assistant","The request could not be completed: "+error.message);})
      .finally(function(){document.getElementById("sendMessage").disabled=false;input.focus();});
  }
  document.getElementById("sendMessage").addEventListener("click",send);
  input.addEventListener("keydown",function(event){if(event.key==="Enter")send();});
  micButton.addEventListener("click",function(){
    if(recorder&&recorder.state==="recording"){micButton.disabled=true;recorder.stop();return;}
    if(!navigator.mediaDevices||!navigator.mediaDevices.getUserMedia||!window.MediaRecorder){
      showWarning("Microphone recording isn't supported in this browser. You can continue by typing.");return;
    }
    startRecording();
  });
  document.getElementById("endCall").addEventListener("click",function(){
    if(!callId)return;
    discardRecording();
    fetch("/api/calls/"+encodeURIComponent(callId)+"/end",{method:"POST"}).then(function(r){return r.json().then(function(data){if(!r.ok)throw new Error(data.error||"Unable to end call");return data;});}).then(function(data){
      window.sessionStorage.removeItem(activeCallStorageKey);
      state.textContent="CALL ENDED";state.className="status-chip status-"+data.status.toLowerCase().replace("_","-");
      active.classList.add("d-none");
      document.getElementById("auditSummary").className="audit-summary "+data.status.toLowerCase();
      document.getElementById("auditSummary").innerHTML="<b>Independent audit: "+vgEscape(data.status)+"</b> · "+data.violations.length+" finding(s). <a class=\"text-link\" href=\"/calls/"+encodeURIComponent(callId)+"\">View evidence →</a> <button class=\"btn btn-sm btn-outline-secondary ms-2\" id=\"newCall\">Start another call</button>";
      document.getElementById("auditSummary").classList.remove("d-none");
      document.getElementById("newCall").addEventListener("click",function(){window.location.reload();});
    }).catch(function(){showWarning("Unable to finalize this call audit. Please retry.");});
  });
  restoreCall();
});
