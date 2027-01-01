"""Optional Chromium integration checks. Uses only an in-page mock transport."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CHROME = os.environ.get("PANEL_TEST_CHROME") or next((p for p in [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    shutil.which("chromium"), shutil.which("google-chrome")] if p and Path(p).is_file()), None)

MOCK = r"""
<script>
window.testPosts = [];
window.forecastReads = 0;
var fixtures = [];
for(var i=0;i<10;i++) {
  var actions=[{id:"on",enabled:true},{id:"off",enabled:true}];
  var kind="switch";
  if(i===2) {kind="media"; actions=["on","off","play","pause","stop","previous","next","volume_up"].map(function(id){return {id:id,enabled:true};});}
  fixtures.push({id:"t"+i,name:"Tile "+i,group:"Home",kind:kind,state:"off",actions:actions,revision:"r"});
}
fixtures[4]={id:"battery",name:"Battery",group:"Home",kind:"sensor",state:"28",unit:"%",device_class:"battery",actions:[]};
fixtures[8]={id:"number",name:"Number",group:"Home",kind:"entity",state:"3",actions:[],
 controls:[{id:"cap_value",label:"Value",type:"number",min:0,max:10,step:1,value:3}]};
fixtures[9]={id:"text",name:"Text",group:"Home",kind:"entity",state:"hello",actions:[],
 controls:[{id:"cap_text",label:"Text",type:"text",min:0,max:100,value:"hello"}]};
fixtures[2].actions.push({id:"source",enabled:true,sources:["HDMI","TV"]});
window.holdState=false;window.held=[];window.failState=false;window.readOnlyState=false;
window.stateReads=0;window.stateStatus=200;
window.XMLHttpRequest=function(){
  var self=this; this.open=function(method,url){
    self.method=method;self.url=url;
    if(url==="api/state" && window.failOpen)throw Error("synchronous open failure");
  };
  this.getResponseHeader=function(name){return name==="X-Panel-Session" && window.mockLanSession ? "lan" : null;};
  this.setRequestHeader=function(){}; this.abort=function(){};
  this.send=function(body){
    var response;
    if(self.url==="api/state"){
      window.stateReads++;
      if(window.failSend)throw Error("synchronous send failure");
      response=window.stateStatus===401 ? {error:"Sign in to the panel.",code:window.signInCode} :
        {tiles:fixtures,connected:!window.backendOffline,read_only:window.readOnlyState};
    }
    else if(self.url==="api/forecast/weather"){window.forecastReads++;response={forecast:[
      {date:"2026-12-29",condition:"partlycloudy",high:30,low:25},{date:"2026-12-30",condition:"rainy",high:29,low:24}]};}
    else if(self.url==="api/request-id") response={id:"1234567890123456"};
    else if(self.url==="api/confirm") response={confirmation:"test"};
    else if(self.url==="api/action"){
      var payload=JSON.parse(body);window.testPosts.push(payload);response={accepted:true};
      fixtures.forEach(function(tile){
        if(tile.id!==payload.id)return;
        if(payload.action==="brightness")tile.brightness=payload.brightness;
        (tile.controls||[]).forEach(function(control){if(control.id===payload.action)control.value=payload.value;});
      });
    }
    else throw Error("Unexpected mock request "+self.url);
    var raw=JSON.stringify(response);
    var code=self.url==="api/state" ? window.stateStatus : 200;
    function deliver(){self.status=code;self.responseText=raw;if(self.onload)self.onload();}
    if(self.url==="api/state" && window.failState){setTimeout(function(){if(self.onerror)self.onerror();},0);return;}
    if(self.url==="api/state" && window.holdState){window.held.push(deliver);return;}
    setTimeout(deliver,0);
  };
};
</script>
"""

CHECKS = r"""
<script>
setTimeout(function(){
 var output=document.createElement("pre");output.id="browser-test-result";document.body.appendChild(output);
 try {
  function check(ok,msg){if(!ok)throw Error(msg);}
  function wait(fn){setTimeout(fn,80);}
  var shell=document.querySelector(".shell");shell.style.width="570px";shell.style.maxWidth="none";
  window.__panelTest.layout();
  var cards=document.querySelectorAll(".grid .tile");
  check(cards.length===10,"fixture tiles");
  check(cards[2].querySelectorAll(".tile-advanced button").length>0 &&
    cards[2].querySelector(".tile-advanced").hidden,"TV starts with extra controls folded");
  var disclosure=cards[2].querySelector(".tile-disclosure");
  check(disclosure.offsetWidth===30 && disclosure.offsetHeight===27,"compact disclosure control");
  check(cards[2].querySelector(".actions").querySelectorAll("button").length===4,"TV shows four primary actions");
  cards[2].querySelector(".tile-disclosure").click();
  window.__panelTest.layout();
  function pos(i){return {x:parseFloat(cards[i].style.left),y:parseFloat(cards[i].style.top),h:cards[i].offsetHeight};}
  check(pos(0).x===pos(5).x && pos(1).x===pos(6).x && pos(2).x===pos(7).x,"column pairing");
  check(pos(5).y < pos(7).y && pos(6).y===pos(5).y,"independent heights");
  check(cards[4].querySelector(".sensor-value").textContent==="28%","battery unit");
  [0,11,12,16,17,18,19,23].forEach(function(h,i){
   check(window.__panelTest.greeting(h)===["Good Morning","Good Morning","Good Afternoon","Good Afternoon",
    "Good Evening","Good Evening","Good Night","Good Night"][i],"greeting "+h);
  });
  var format=document.getElementById("clock-format");format.value="12";format.dispatchEvent(new Event("change"));
  check(window.__panelTest.time(new Date(2020,0,1,0,0))==="12:00 AM","midnight");
  check(window.__panelTest.time(new Date(2020,0,1,12,0))==="12:00 PM","noon");
  check(JSON.parse(localStorage.getItem("home-panel-settings-v1")).clockFormat==="12","clock persistence");
  shell.style.width="350px";window.__panelTest.layout();
  cards=document.querySelectorAll(".grid .tile");
  check(pos(0).x===pos(3).x,"narrow layout");
  var size=document.getElementById("tile-size");size.value="150";size.dispatchEvent(new Event("input"));
  check(pos(0).x===pos(2).x,"scaled layout");
  document.getElementById("settings-open").click();
  check(document.querySelectorAll(".color-swatch").length>=6,"settings colors");
  document.querySelector(".color-swatch").click();
  check(!!document.querySelector(".color-wheel"),"spectrum picker");
  document.querySelector(".settings-tile button[aria-expanded]").click();
  check(document.querySelectorAll(".setting-action-row select").length>0,"action settings");
  var hex=document.querySelector(".color-entry input");hex.value="#123456";hex.dispatchEvent(new Event("change"));
  check(JSON.parse(localStorage.getItem("home-panel-settings-v1")).colors["--text-color"]==="#123456","color persistence");
  document.getElementById("settings-close").click();
  check(window.testPosts.length===0,"no automatic action");
  size.value="100";size.dispatchEvent(new Event("input"));
  [320,375,480,667,900].forEach(function(width){
    [85,100,180].forEach(function(scale){
      shell.style.width=width+"px";size.value=scale;size.dispatchEvent(new Event("input"));
      window.__panelTest.layout();
      var group=document.querySelector(".grid"), tiles=group.querySelectorAll(".tile"), max=group.clientWidth;
      for(var j=0;j<tiles.length;j++){
        var left=parseFloat(tiles[j].style.left), w=parseFloat(tiles[j].style.width);
        check(left>=0 && left+w<=max+1,"horizontal bounds "+width+"/"+scale);
        for(var k=0;k<j;k++){
          var other=tiles[k], x=parseFloat(other.style.left), y=parseFloat(other.style.top);
          if(Math.abs(x-left)<1)check(parseFloat(tiles[j].style.top)>=y+other.offsetHeight,"no overlap");
        }
      }
    });
  });
  size.value="100";size.dispatchEvent(new Event("input"));
  var slider=document.querySelector(".tile.entity .cap-control input");
  check(!!slider,"capability slider");slider.value="4";slider.dispatchEvent(new Event("change"));
  wait(function(){
   try {
    check(window.testPosts.length===1 && window.testPosts[0].action==="cap_value" &&
     window.testPosts[0].value===4,"one mocked action");
    var textInput=document.querySelector('.tile.entity input[aria-label="Text Text"]');
    var source=document.querySelector('.tile.media select');
    check(!!textInput && !!source,"editable controls");
    textInput.focus();textInput.value="draft text";textInput.dispatchEvent(new Event("input"));textInput.setSelectionRange(2,5);
    source.value="TV";fixtures[0].state="on";
    window.__panelTest.refresh();
    wait(function(){try{
      check(document.querySelector('.tile.entity input[aria-label="Text Text"]')===textInput,"same input node");
      check(document.activeElement===textInput && textInput.value==="draft text" &&
       textInput.selectionStart===2 && textInput.selectionEnd===5,"draft and caret retained");
      check(document.querySelector('.tile.media select')===source && source.value==="TV","source retained");
      check(window.testPosts.length===1,"poll never submits");
      window.failState=true;window.__panelTest.refresh();
      wait(function(){try{
        check(document.querySelector('.tile.entity input[aria-label="Text Text"]')===textInput,"offline keeps node");
        check(textInput.disabled && textInput.value==="draft text","offline locks and preserves draft");
        window.failState=false;window.holdState=true;window.__panelTest.refresh();
        check(window.held.length===1,"held request");
        window.holdState=false;fixtures[0].state="off";window.__panelTest.wake();
        wait(function(){try{
          window.held[0]();
          check(!textInput.disabled && textInput.value==="draft text","reconnect preserves draft");
          check(document.querySelector('.tile .state').textContent==="Off","late response ignored");
          window.readOnlyState=true;window.__panelTest.refresh();
          wait(function(){try{
          check(document.querySelector(".tile .actions button").disabled,"read-only change locks actions");
          window.__panelTest.sleep();check(!document.getElementById("standby-screen").hidden,"standby");
          document.getElementById("standby-screen").click();
          check(document.getElementById("standby-screen").hidden,"wake");
          check(window.testPosts.length===1,"wake never submits");
          output.textContent="PASS";
          }catch(e){output.textContent="FAIL: "+e.message;}});
        }catch(e){output.textContent="FAIL: "+e.message;}});
      }catch(e){output.textContent="FAIL: "+e.message;}});
    }catch(e){output.textContent="FAIL: "+e.message;}});
   }catch(e){output.textContent="FAIL: "+e.message;}
  });
 } catch(e){output.textContent="FAIL: "+e.message;}
},150);
</script>
"""

RECOVERY_CHECKS = r"""
<script>
setTimeout(async function(){
  var result=document.createElement("pre");result.id="browser-test-result";document.body.appendChild(result);
  var api=window.__panelTest, realNow=Date.now, elapsed=0;
  function check(ok,message){if(!ok)throw Error(message);}
  function el(id){return document.getElementById(id);}
  function wait(){return new Promise(function(resolve){setTimeout(resolve,40);});}
  function action(){return document.querySelector(".tile .actions button");}
  function advance(ms){elapsed+=ms;api.poll();}
  Date.now=function(){return realNow()+elapsed;};
  try {
    check(!action().disabled,"panel starts live");
    window.failOpen=true;api.refresh();await wait();
    check(action().disabled && !el("state-retry").hidden,"opening XHR can fail without locking future polling");
    window.failOpen=false;window.failSend=true;advance(5000);await wait();
    check(action().disabled,"synchronous send failure keeps state unverified");
    window.failSend=false;advance(9000);await wait();
    check(!action().disabled && el("state-retry").hidden,"bounded automatic retries recover without reload");
    fixtures[0].state="on";window.holdState=true;api.refresh();
    var outstanding=window.stateReads;
    api.poll();check(window.stateReads===outstanding,"only one status request in flight");
    advance(20000);
    check(action().disabled,"resumed timer expires a hung status request");
    fixtures[0].state="off";window.holdState=false;window.dispatchEvent(new Event("online"));await wait();
    check(!action().disabled,"online event recovers after a frozen request");
    window.held[0]();
    check(!action().disabled,"late response from old request is ignored");
    window.backendOffline=true;api.refresh();await wait();
    check(action().disabled && el("panel-sign-in").hidden,"HA outage keeps browser session");
    window.backendOffline=false;advance(5000);await wait();
    check(!action().disabled,"HA returning to service restores controls");
    window.mockLanSession=true;api.refresh();await wait();
    check(!el("panel-sign-out").hidden,"direct LAN session offers local sign out");
    window.stateStatus=401;window.signInCode="panel_sign_in_required";api.refresh();await wait();
    check(!el("panel-sign-in").hidden && action().disabled,"revoked LAN session exposes sign-in link");
    window.stateStatus=200;el("state-retry").click();await wait();
    check(el("panel-sign-in").hidden && !action().disabled,"retry picks up an authenticated browser again");
    window.dispatchEvent(new Event("pagehide"));
    var count=window.stateReads;api.poll();check(window.stateReads===count,"hidden page does not poll");
    var event=new Event("pageshow");Object.defineProperty(event,"persisted",{value:true});
    window.dispatchEvent(event);await wait();
    api.sleep();count=window.stateReads;api.poll();
    check(window.stateReads===count,"standby pauses polling");
    el("standby-screen").click();await wait();
    check(!action().disabled && window.stateReads===count+1,"standby wake resyncs in place");
    check(window.testPosts.length===0,"connection recovery never posts a device command");
    result.textContent="PASS";
  }catch(error){result.textContent="FAIL: "+error.message;}
  Date.now=realNow;
},150);
</script>
"""

LAYOUT_COLOR_CHECKS = r"""
<script>
setTimeout(function(){
  var output=document.createElement("pre");output.id="browser-test-result";document.body.appendChild(output);
  function check(ok,message){if(!ok)throw Error(message);}
  function step(fn,delay){setTimeout(function(){try{fn();}catch(e){output.textContent="FAIL: "+e.message;}},delay||80);}
  function byId(id){return document.getElementById(id);}
  function tiles(){return document.querySelectorAll(".grid .tile");}
  function luminance(color) {
    var channels=color.match(/[\d.]+/g).slice(0,3).map(function(value){
      var linear=Number(value)/255;
      return linear<=0.04045?linear/12.92:Math.pow((linear+0.055)/1.055,2.4);
    });
    return 0.2126*channels[0]+0.7152*channels[1]+0.0722*channels[2];
  }
  function legible(button, size) {
    var style=getComputedStyle(button), text=luminance(style.color), fill=luminance(style.backgroundColor);
    return style.opacity==="1" && style.backgroundColor.indexOf("rgb(")===0 &&
      (Math.max(text,fill)+0.05)/(Math.min(text,fill)+0.05)>=4.5 &&
      button.offsetWidth>=size && button.offsetHeight>=size;
  }
  function edit(){byId("settings-open").click();byId("layout-open").click();}
  function mouse(target,type,event){target.dispatchEvent(new MouseEvent(type,{bubbles:true,button:0,
    clientX:event.left+22,clientY:event.top+20,cancelable:true}));}
  function touch(target,type,rect){
    var event=new Event(type,{bubbles:true,cancelable:true});
    var point={identifier:17,clientX:rect.left+22,clientY:rect.top+20};
    Object.defineProperty(event,"changedTouches",{value:[point]});
    Object.defineProperty(event,"touches",{value:type==="touchend"?[]:[point]});
    target.dispatchEvent(event);
  }
  step(function(){
    var first=tiles()[0], second=tiles()[1], initial=byId("tiles").textContent;
    var before=JSON.parse(localStorage.getItem("home-panel-settings-v1")||"{}");
    edit();
    check(!byId("layout-tools").hidden && first.querySelector(".actions button").disabled,"layout locks controls");
    check(legible(byId("layout-cancel"),32) && legible(byId("layout-done"),32),"toolbar buttons have readable contrast");
    check(legible(byId("layout-earlier"),32) && legible(byId("layout-later"),32),"disabled arrows are legible");
    check(legible(first.querySelector(".drag-handle"),27),"compact drag handle is legible");
    var handle=first.querySelector(".drag-handle"), source=handle.getBoundingClientRect(), target=second.getBoundingClientRect();
    mouse(handle,"mousedown",source);
    mouse(document,"mousemove",target);
    check(second.classList.contains("drop-target"),"drop target highlighted");
    mouse(document,"mouseup",target);
    check(tiles()[0]===second && tiles()[1]===first,"drag moves keyed card");
    check(window.testPosts.length===0,"layout never posts");
    step(function(){
      byId("layout-cancel").click();
      check(tiles()[0]===first,"Cancel restores order");
      check(JSON.stringify(JSON.parse(localStorage.getItem("home-panel-settings-v1")||"{}"))===JSON.stringify(before),
        "Cancel leaves preferences intact");
      edit();
      first.querySelector(".drag-handle").click();byId("layout-later").click();
      byId("layout-done").click();
      var saved=JSON.parse(localStorage.getItem("home-panel-settings-v1"));
      check(saved.order[0]==="t1" && saved.order[1]==="t0","Done persists order");
      var swatch=first.querySelector(".lamp-swatch");
      check(first.querySelector(".tile-advanced").hidden,"light extras start folded");
      first.querySelector(".tile-disclosure").click();
      check(!first.querySelector(".tile-advanced").hidden,"light extras expand");
      check(swatch && swatch.firstChild.style.backgroundColor==="rgb(10, 20, 30)","swatch shows HA value");
      swatch.click();
      check(!byId("lamp-color-view").hidden && byId("lamp-color-apply").disabled,"picker starts with no draft change");
      check(!!byId("lamp-color-picker").querySelector(".color-wheel"),"device picker uses color wheel");
      byId("lamp-color-presets").children[0].click();
      check(window.testPosts.length===0,"picking color sends no POST");
      byId("lamp-color-cancel").click();
      check(window.testPosts.length===0 && byId("lamp-color-view").hidden,"color Cancel");
      swatch.click();byId("lamp-color-presets").children[2].click();
      fixtures[0].controls[0].value="#182836";window.__panelTest.refresh();
      step(function(){
        check(swatch.firstChild.style.backgroundColor==="rgb(24, 40, 54)","poll updates reported swatch");
        byId("lamp-color-apply").click();byId("lamp-color-apply").click();
        step(function(){
          check(window.testPosts.length===1 && window.testPosts[0].value==="#3478f6","Apply sends one draft color");
          var brightness=first.querySelector(".brightness");
          brightness.value="35";brightness.dispatchEvent(new Event("input"));brightness.dispatchEvent(new Event("change"));
          step(function(){
            check(window.testPosts.length===2 && window.testPosts[1].brightness===35,"one brightness POST");
            fixtures[0].brightness=72;window.__panelTest.refresh();
            step(function(){
              check(brightness.value==="72","brightness follows external HA change after submit");
              window.holdState=true;
              second.querySelector(".actions button").click();
              step(function(){
                check(window.testPosts.length===3 && window.held.length===1,"action verification held");
                Object.defineProperty(document,"hidden",{configurable:true,value:true});
                document.dispatchEvent(new Event("visibilitychange"));
                Object.defineProperty(document,"hidden",{configurable:true,value:false});
                window.holdState=false;fixtures[1].state="on";
                document.dispatchEvent(new Event("visibilitychange"));window.held[0]();
                step(function(){
                  check(!second.querySelectorAll(".actions button")[1].disabled,"controls reopen after canceled verification");
                  check(window.testPosts.length===3,"resume never replays");
                  window.readOnlyState=true;window.__panelTest.refresh();
                  step(function(){
                    check(byId("status").textContent.indexOf("Read only")!==-1,"visible read-only reason");
                    var canvas=HTMLCanvasElement.prototype.getContext;
                    HTMLCanvasElement.prototype.getContext=function(){return null;};
                    swatch.click();byId("lamp-color-presets").children[0].click();
                    HTMLCanvasElement.prototype.getContext=canvas;
                    check(!!byId("lamp-color-picker").querySelector('input[aria-label="Red"]'),"non-canvas RGB fallback");
                    check(byId("lamp-color-apply").disabled,"read-only color cannot apply");
                    byId("lamp-color-cancel").click();edit();
                    check(!byId("layout-tools").hidden,"read-only allows local layout editing");
                    var touchHandle=second.querySelector(".drag-handle");
                    var touchSource=touchHandle.getBoundingClientRect(), touchTarget=first.getBoundingClientRect();
                    touch(touchHandle,"touchstart",touchSource);
                    touch(document,"touchmove",touchTarget);
                    touch(document,"touchend",touchTarget);
                    check(tiles()[0]===first,"touch reorders in read-only");
                    second.querySelector(".actions button").click();
                    step(function(){
                      byId("layout-cancel").click();
                      check(tiles()[0]===second,"touch cancel restores saved order");
                      check(window.testPosts.length===3,"blocked actions add no POST");
                      output.textContent="PASS";
                    },350);
                  });
                });
              });
            });
          });
        });
      });
    },350);
  });
},150);
</script>
"""

WIZARD_MOCK = r"""
<script>
window.wizardSaves=[];window.wizardErrors=[];
window.onerror=function(message){window.wizardErrors.push(String(message));};
window.XMLHttpRequest=function(){
 var x=this, path;
 this.open=function(method,url){path=url;};this.setRequestHeader=function(){};
 this.abort=function(){};
 this.send=function(body){
  var data=JSON.parse(body), result={}, delay=0;
  if(path==="api/status")result={username:"test",url:"http://initial",tiles:[],camera:"camera.old",
    haos:true,lan_enabled:true,lan_ready:true,lan_port:24443,cert_ready:true};
  else if(path==="api/catalog"){
   var name=data.url==="http://old"?"Old":"New";delay=name==="Old"?100:5;
   result={tiles:[{id:name.toLowerCase(),name:name,group:"Devices",kind:"switch",
    actions:{on:{entity:"switch."+name.toLowerCase(),service:"switch.turn_on"}}}],
    items:[{entity:"switch."+name.toLowerCase(),name:name}],cameras:[{entity:"camera.old",name:"Camera"}]};
  } else if(path==="api/registry")result={registry:{"switch.new":{area:"Room",device:"Device"}}};
  else if(path==="api/dashboards")result={dashboards:[{path:"lovelace",title:"Overview"}]};
  else if(path==="api/views")result={views:[]};
  else if(path==="api/pair-code")result={code:"MOCK-only",lan_port:24443};
  else if(path==="api/save"){window.wizardSaves.push(data);result={saved:true};delay=40;}
  else throw Error("Unexpected mock request "+path);
  setTimeout(function(){x.status=200;x.responseText=JSON.stringify(result);x.readyState=4;
    if(x.onreadystatechange)x.onreadystatechange();},delay);
 };
};
</script>
"""

RESIZE_CHECKS = r"""
<script>
setTimeout(function () {
  var out=document.createElement("pre");out.id="browser-test-result";document.body.appendChild(out);
  var shell=document.querySelector(".shell"), key="home-panel-settings-v1", api=window.__panelTest;
  function check(ok,message){if(!ok)throw Error(message);}
  function el(id){return document.getElementById(id);}
  function open(){el("settings-open").click();el("layout-open").click();}
  function set(input,value){input.value=value;input.dispatchEvent(new Event("change"));}
  function width(px){shell.style.width=px+"px";api.layout();}
  function mouse(target,type,x,y){target.dispatchEvent(new MouseEvent(type,{bubbles:true,cancelable:true,button:0,clientX:x,clientY:y}));}
  try {
    shell.style.maxWidth="none";width(660);
    var tv=document.querySelector(".tile.media"), initial=tv.offsetWidth, resize=tv.querySelector(".resize-handle");
    var panel=el("layout-size-panel"), columns=el("layout-width"), height=el("layout-height");
    check(panel.hidden,"size panel hidden in normal mode");
    open();tv.querySelector(".drag-handle").click();el("layout-resize").click();
    set(columns,3);set(height,480);api.layout();
    check(tv.offsetWidth>=initial*2.9 && tv.offsetHeight>=480,"independent size draft");
    el("layout-cancel").click();api.layout();
    check(tv.offsetWidth===initial && panel.hidden,"cancel restores size and closes editor");
    open();tv.querySelector(".drag-handle").click();el("layout-resize").click();set(columns,2);set(height,400);
    el("layout-done").click();api.layout();
    check(JSON.parse(localStorage.getItem(key)).sizes.t2.width===2 &&
      JSON.parse(localStorage.getItem(key)).sizes.t2.height===400,"save dimensions");
    var widthTwo=tv.offsetWidth;
    [85,100,180].forEach(function(scale){
      set(el("tile-size"),scale);
      [320,375,480,667,900].forEach(function(px){
        width(px);
        var group=document.querySelector(".grid"), cards=group.querySelectorAll(".tile");
        var surface=group.getBoundingClientRect();
        function geometry(){
          return Array.prototype.map.call(cards,function(card){
            return [card.style.left,card.style.top,card.offsetWidth,card.offsetHeight].join("|");
          }).join(";");
        }
        var normal=geometry();
        open();api.layout();
        check(normal===geometry() && surface.top===group.getBoundingClientRect().top,"edit geometry "+px+"/"+scale);
        el("layout-cancel").click();api.layout();surface=group.getBoundingClientRect();
        for(var i=0;i<cards.length;i++){
          var a=cards[i].getBoundingClientRect();
          check(a.left>=surface.left-1 && a.right<=surface.right+1,"tile bounds "+px+"/"+scale);
          for(var j=0;j<i;j++){
            var b=cards[j].getBoundingClientRect();
            check(Math.min(a.right,b.right)-Math.max(a.left,b.left)<=1 ||
              Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)<=1,"no rectangle overlap");
          }
        }
      });
    });
    set(el("tile-size"),100);
    width(175);check(tv.offsetWidth===document.querySelector(".grid").clientWidth,"fits one column");
    width(660);check(tv.offsetWidth===widthTwo,"restores requested width after rotation");
    open();tv.querySelector(".drag-handle").click();api.layout();
    var point=resize.getBoundingClientRect();
    mouse(resize,"mousedown",point.left+10,point.top+10);
    mouse(document,"mousemove",point.left+10+tv._layoutStep,point.top+35);
    mouse(document,"mouseup",point.left+10+tv._layoutStep,point.top+35);
    api.layout();check(tv.offsetWidth>widthTwo,"corner drag spans one more column");
    setTimeout(function(){
      try {
        resize.click();el("layout-reset-size").click();el("layout-done").click();api.layout();
        check(!JSON.parse(localStorage.getItem(key)).sizes.t2 && tv.offsetWidth===initial,"reset to one column and automatic height");
        check(window.testPosts.length===0,"resizes never post actions");
        out.textContent="PASS";
      }catch(e){out.textContent="FAIL: "+e.message;}
    },350);
  }catch(e){out.textContent="FAIL: "+e.message;}
},150);
</script>
"""

HEIGHT_SNAP_CHECKS = r"""
<script>
setTimeout(async function () {
  var out=document.createElement("pre");out.id="browser-test-result";document.body.appendChild(out);
  var api=window.__panelTest, shell=document.querySelector(".shell"), key="home-panel-settings-v1";
  function check(ok,message){if(!ok)throw Error(message);}
  function el(id){return document.getElementById(id);}
  function open(){el("settings-open").click();el("layout-open").click();api.layout();}
  function width(px){shell.style.width=px+"px";api.layout();}
  function settle(){return new Promise(function(resolve){setTimeout(resolve,350);});}
  function touch(target,type,x,y){
    var event=new Event(type,{bubbles:true,cancelable:true});
    event.changedTouches=[{clientX:x,clientY:y,identifier:9}];event.touches=event.changedTouches;
    target.dispatchEvent(event);
  }
  function bottom(tile){return parseFloat(tile.style.top)+tile.offsetHeight;}
  try {
    shell.style.maxWidth="none";width(667);
    var cards=document.querySelectorAll(".tile"), left=cards[0], source=cards[1], right=cards[2];
    var original=source.offsetHeight, peerHeight=left.offsetHeight, tvHeight=cards[3].offsetHeight;
    check(original>peerHeight && right.offsetHeight===peerHeight,"fixture has one uneven tile");
    open();source.querySelector(".drag-handle").click();
    var handle=source.querySelector(".resize-handle"), start=handle.getBoundingClientRect();
    var x=start.left+10, y=start.top+10, dy=peerHeight-original+4;
    touch(handle,"touchstart",x,y);
    touch(document,"touchmove",x,y+dy);api.layout();
    check(bottom(source)===bottom(left) && bottom(source)===bottom(right),"touch resize snaps to both neighbors");
    check(!!document.querySelector(".resize-match"),"resize highlights the matched tile");
    touch(document,"touchend",x,y+dy);
    check(!document.querySelector(".resize-match"),"ending resize clears the highlight");
    await settle();el("layout-cancel").click();api.layout();
    check(source.offsetHeight===original,"Cancel restores the previous height");
    open();source.querySelector(".drag-handle").click();el("layout-resize").click();
    check(!el("layout-match-height").disabled,"height matching is available in Resize");
    el("layout-match-height").click();api.layout();
    check(source.offsetHeight===peerHeight && cards[3].offsetHeight===tvHeight,"matches only the selected tile");
    el("layout-done").click();api.layout();
    var size=JSON.parse(localStorage.getItem(key)).sizes.t1;
    check(size.width===1 && Math.round(size.height*1.25)===peerHeight,"saved height matches at fractional scale");
    width(375);
    check(bottom(source)===bottom(left),"matching peers stay even after responsive layout");
    check(window.testPosts.length===0,"matching and resizing never post device actions");
    out.textContent="PASS";
  }catch(error){out.textContent="FAIL: "+error.message;}
},150);
</script>
"""

PLACEMENT_AND_BUTTON_CHECKS = r"""
<script>
setTimeout(async function () {
  var out=document.createElement("pre");out.id="browser-test-result";document.body.appendChild(out);
  var api=window.__panelTest, shell=document.querySelector(".shell"), key="home-panel-settings-v1";
  function check(ok,message){if(!ok)throw Error(message);}
  function el(id){return document.getElementById(id);}
  function open(){el("settings-open").click();el("layout-open").click();api.layout();}
  function set(input,value){input.value=value;input.dispatchEvent(new Event("change"));}
  function saved(){return JSON.parse(localStorage.getItem(key));}
  function settle(){return new Promise(function(resolve){setTimeout(resolve,350);});}
  function point(target,type,x,y,touch){
    var event=touch ? new Event(type,{bubbles:true,cancelable:true}) :
      new MouseEvent(type,{bubbles:true,cancelable:true,button:0,clientX:x,clientY:y});
    if(touch){event.changedTouches=[{clientX:x,clientY:y,identifier:7}];event.touches=event.changedTouches;}
    target.dispatchEvent(event);
  }
  function drop(card,group,touch,x,y){
    var handle=card.querySelector(".drag-handle"), grip=handle.getBoundingClientRect();
    var surface=group.getBoundingClientRect(), fromX=grip.left+10, fromY=grip.top+10;
    var toX=x===undefined ? surface.left+group.clientWidth*.30 : x;
    var toY=y===undefined ? surface.bottom+(group===el("tiles").lastChild ? 50 : -70) : y;
    point(handle,touch?"touchstart":"mousedown",fromX,fromY,touch);
    point(document,touch?"touchmove":"mousemove",toX,toY,touch);
    var preview=group.querySelector(".placement-preview");
    check(!!preview && !preview.classList.contains("inserting"),"empty slot shows a placement preview");
    var position=preview.style.left+"|"+preview.style.top;
    point(document,touch?"touchend":"mouseup",toX,toY,touch);api.layout();
    check(!document.querySelector(".placement-preview"),"drop clears preview");
    check(position===card.style.left+"|"+card.style.top,"drop lands at its preview");
  }
  function geometry(card){
    return [card.style.left,card.style.top,card.offsetWidth,card.offsetHeight].join("|");
  }
  function dropNear(card,group,left,top){
    var grip=card.querySelector(".drag-handle").getBoundingClientRect();
    var rect=card.getBoundingClientRect(), surface=group.getBoundingClientRect();
    drop(card,group,false,surface.left+left+grip.left-rect.left+10,surface.top+top+grip.top-rect.top+10);
  }
  function bounds(){
    Array.prototype.forEach.call(document.querySelectorAll(".grid"),function(group){
      var cards=group.querySelectorAll(".tile"), surface=group.getBoundingClientRect();
      for(var i=0;i<cards.length;i++){
        var a=cards[i].getBoundingClientRect();
        check(a.left>=surface.left-1 && a.right<=surface.right+1,"responsive tile bounds");
        for(var j=0;j<i;j++){
          var b=cards[j].getBoundingClientRect();
          check(Math.min(a.right,b.right)-Math.max(a.left,b.left)<=1 ||
            Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)<=1,"responsive tiles do not overlap");
        }
      }
    });
  }
  try {
    shell.style.maxWidth="none";shell.style.width="660px";api.layout();
    var card=document.querySelector(".tile"), original=card.parentNode, initial=card.style.top;
    var neighbors=Array.prototype.slice.call(original.querySelectorAll(".tile"),1), home=geometry(card);
    var baseline=neighbors.map(geometry).join(";");
    open();
    check(geometry(card)===home && neighbors.map(geometry).join(";")===baseline,"opening edit preserves all tile sizes and gaps");
    card.querySelector(".drag-handle").click();el("layout-resize").click();api.layout();
    check(geometry(card)===home && neighbors.map(geometry).join(";")===baseline,"size controls overlay the dashboard");
    var slotTile=neighbors[4], slotBefore=geometry(slotTile), slotTop=parseFloat(slotTile.style.top);
    var adjacent=neighbors[9], adjacentBefore=geometry(adjacent);
    check(parseFloat(adjacent.style.top)>slotTop && adjacent.style.left===slotTile.style.left,"fixture has room for exactly one tile");
    dropNear(slotTile,original,card._layoutStep*3+8,original.clientHeight-90);
    check(Math.abs(parseFloat(slotTile.style.left)-card._layoutStep*3)<.01,"free drop snaps to a column");
    dropNear(slotTile,original,8,slotTop+9);
    check(geometry(slotTile)===slotBefore && geometry(adjacent)===adjacentBefore,"imprecise drop fills the original slot");
    drop(card,original,false);
    check(parseFloat(card.style.left)>0 && parseFloat(card.style.top)>120,"draft free placement");
    check(neighbors.map(geometry).join(";")===baseline,"free move keeps neighboring slots");
    await settle();
    el("layout-cancel").click();api.layout();
    check(card.style.top===initial && card.parentNode===original,
      "cancel restores placement ("+initial+" to "+card.style.top+", same group "+(card.parentNode===original)+")");
    open();drop(card,original,true);await settle();el("layout-done").click();api.layout();
    var anchor=saved().positions.t0;
    check(anchor.group==="Home" && anchor.x>0 && anchor.y>120,"touch drop saved both coordinates");
    check(Math.abs(parseFloat(card.style.top)-anchor.y)<2,"saved vertical gap survives exit");
    check(neighbors.map(geometry).join(";")===baseline,"saving free placement keeps neighboring slots");
    [320,375,667,900].forEach(function(px){shell.style.width=px+"px";api.layout();bounds();});
    shell.style.width="660px";api.layout();open();
    var other=document.querySelectorAll(".grid")[1];
    drop(card,other,false);check(card.parentNode===other,"free placement in another section");
    await settle();
    el("layout-cancel").click();api.layout();
    check(card.parentNode===original && saved().positions.t0.group==="Home","cancel restores section");
    open();card.querySelector(".drag-handle").click();el("layout-resize").click();
    el("layout-auto-place").click();el("layout-done").click();api.layout();
    check(!saved().positions.t0 && card.style.top===initial,"Auto place clears anchor");
    el("settings-open").click();
    var tileSettings=document.querySelector(".settings-tile");
    tileSettings.querySelector("[aria-expanded]").click();
    var bulk=tileSettings.querySelector(".all-button-mode");
    check(bulk.value==="default","uniform default appearance");
    set(bulk,"icon");
    var rows=tileSettings.querySelectorAll(".setting-action-row");
    var on=rows[0].querySelector("select"), off=rows[1].querySelector("select");
    check(on.value==="icon" && off.value==="icon" && bulk.value==="icon","bulk applies icon mode");
    set(on,"custom");set(rows[0].querySelector('input[aria-label="Button label"]'), "Lamp on");
    check(bulk.value==="mixed" && bulk.options[bulk.selectedIndex].textContent==="Custom","per-button override is mixed");
    set(bulk,"default");
    check(on.value==="default" && off.value==="default","bulk restores both defaults");
    set(bulk,"custom");
    check(rows[0].querySelector('input[aria-label="Button label"]').value==="Lamp on","custom label preserved");
    var later=rows[0].querySelector(".setting-action-order button:last-child");
    later.click();el("settings-close").click();api.layout();
    check(saved().tiles.t0.actionOrder.join(",")==="off,on","button order persisted");
    var buttons=document.querySelectorAll(".tile .actions button");
    check(buttons[0].textContent==="Off" && buttons[1].textContent==="Lamp on","dashboard follows button order");
    el("settings-open").click();
    var tvSettings=document.querySelectorAll(".settings-tile")[2];
    tvSettings.querySelector("[aria-expanded]").click();
    tvSettings.querySelector('[aria-label="Move On later"]').click();
    tvSettings.querySelector('[aria-label="Move Stop later"]').click();
    el("settings-close").click();api.layout();
    var tv=document.querySelector(".tile.media");
    check(tv.querySelector(".actions button").textContent==="Off" &&
      tv.querySelector(".tile-advanced .actions button").textContent==="Previous","TV order within primary and extra buttons");
    check(tv.querySelector(".tile-advanced").hidden,"TV extra buttons stay collapsed");
    check(window.testPosts.length===0,"layout and button settings never post device actions");
    out.textContent="PASS";
  }catch(error){out.textContent="FAIL: "+error.message;}
},150);
</script>
"""

RESPONSIVE_INSERT_CHECKS = r"""
<script>
setTimeout(async function () {
  var out=document.createElement("pre");out.id="browser-test-result";document.body.appendChild(out);
  var shell=document.querySelector(".shell"), api=window.__panelTest, key="home-panel-settings-v1";
  function check(ok,message){if(!ok)throw Error(message);}
  function el(id){return document.getElementById(id);}
  function width(px){shell.style.width=px+"px";api.layout();}
  function top(tile){return parseFloat(tile.style.top);}
  function open(){el("settings-open").click();el("layout-open").click();api.layout();}
  function saved(){return JSON.parse(localStorage.getItem(key));}
  function cards(group){return Array.prototype.slice.call(group.querySelectorAll(".tile"));}
  function order(group){return cards(group).map(function(card){return card._tile.id;});}
  function settle(){return new Promise(function(resolve){setTimeout(resolve,350);});}
  function point(target,type,x,y,touch){
    var e=touch ? new Event(type,{bubbles:true,cancelable:true}) :
      new MouseEvent(type,{bubbles:true,cancelable:true,button:0,clientX:x,clientY:y});
    if(touch){e.changedTouches=[{clientX:x,clientY:y,identifier:1}];e.touches=e.changedTouches;}
    target.dispatchEvent(e);
  }
  function dragToTop(tile,touch){
    var group=tile.parentNode, handle=tile.querySelector(".drag-handle");
    var grip=handle.getBoundingClientRect(), surface=group.getBoundingClientRect();
    var x=surface.right-18, y=surface.top+15;
    point(handle,touch?"touchstart":"mousedown",grip.left+10,grip.top+10,touch);
    point(document,touch?"touchmove":"mousemove",x,y,touch);
    var preview=group.querySelector(".placement-preview.inserting");
    check(preview && parseFloat(preview.style.top)===0,"drop previews insertion at the top");
    point(document,touch?"touchend":"mouseup",x,y,touch);api.layout();
    check(top(tile)===0 && order(group)[0]==="weather","wide tile inserted as first");
    var below=cards(group).slice(1);
    check(below.every(function(card){return top(card)>=tile.offsetHeight;}),"insertion makes room in both columns");
  }
  try {
    shell.style.maxWidth="none";width(667);
    var weather=document.querySelector(".tile.weather"), group=weather.parentNode;
    var gaming=cards(group)[1], lab=cards(group)[2];
    check(weather._layoutColumns===4 && top(weather)===0 && top(gaming)===0,"wide landscape with legacy manual tiles");
    var landscape=weather.offsetWidth;
    width(375);
    check(weather._layoutColumns===2 && weather.offsetWidth===group.clientWidth && weather.offsetWidth<landscape,
      "weather span shrinks from three columns to two");
    check(top(weather)===0 && top(gaming)>=weather.offsetHeight && top(lab)>=weather.offsetHeight,
      "portrait starts with weather and flows the next tiles below");
    width(520);
    check(weather._layoutColumns===3 && top(weather)===0 && top(gaming)>=weather.offsetHeight,
      "legacy coordinates also reflow when weather spans a three-column screen");
    width(280);
    check(weather._layoutColumns===1 && top(weather)===0 && top(gaming)>=weather.offsetHeight,"single column also starts with weather");
    width(667);
    check(top(weather)===0 && top(gaming)===0 && weather.offsetWidth===landscape,"rotation restores landscape coordinates");
    width(375);open();
    weather.querySelector(".drag-handle").click();
    el("layout-later").click();el("layout-later").click();el("layout-later").click();
    el("layout-done").click();api.layout();
    var previous=order(group), originalTop=top(weather);
    check(previous.indexOf("weather")===3 && originalTop>0,"fixture starts insertion with weather below other tiles");
    open();dragToTop(weather,false);
    check(order(group).slice(1).join(",")===previous.filter(function(id){return id!=="weather";}).join(","),
      "insertion preserves the order of other tiles");
    await settle();el("layout-cancel").click();api.layout();
    check(top(weather)===originalTop && order(group).join(",")===previous.join(","),"Cancel restores pre-insertion layout");
    open();dragToTop(weather,true);await settle();el("layout-done").click();api.layout();
    check(saved().order[0]==="weather" && saved().positions.weather.columns===2,"Done saves insertion order and column count");
    width(667);check(top(weather)===0 && weather.offsetWidth===landscape,"inserted weather stays first in landscape");
    width(375);check(top(weather)===0 && top(gaming)>=weather.offsetHeight,"inserted weather stays first in portrait");
    check(window.testPosts.length===0,"inserting and rotating never post device actions");
    out.textContent="PASS";
  }catch(error){out.textContent="FAIL: "+error.message;}
},150);
</script>
"""

WIZARD_CHECKS = r"""
<script>
setTimeout(function(){
 var output=document.createElement("pre");output.id="browser-test-result";document.body.appendChild(output);
 function check(ok,msg){if(!ok)throw Error(msg);}
 function later(fn){setTimeout(function(){try{fn();}catch(e){output.textContent="FAIL: "+e.message;}},150);}
 try{
  document.getElementById("url").value="http://old";document.getElementById("connect").click();
  document.getElementById("url").value="http://new";document.getElementById("connect").click();
  later(function(){
   var list=document.getElementById("list");
   check(list.textContent.indexOf("New")>=0 && list.textContent.indexOf("Old")<0,"late catalog ignored");
   var camera=document.getElementById("camera");camera.value="";camera.dispatchEvent(new Event("change"));
   document.getElementById("connect").click();
   later(function(){
    check(camera.value==="","explicit no camera preserved");
    var selected=list.querySelector("input[type=checkbox]");check(!!selected,"selectable catalog");
    selected.checked=true;selected.dispatchEvent(new Event("change"));
    check(document.getElementById("selected").textContent.indexOf("Up")>=0,"selection and reorder");
    document.getElementById("save").click();document.getElementById("save").click();
    later(function(){
     check(window.wizardSaves.length===1 && window.wizardSaves[0].camera==="","one save snapshot");
     check(document.getElementById("finish").style.display!=="none","save feedback");
     check(window.wizardErrors.length===0,"no console errors");
     var host=document.getElementById("host"), pair=document.getElementById("pair");
     host.value="https://panel.example:12345/pair";host.dispatchEvent(new Event("input"));
     check(!pair.disabled && document.querySelector("#lan-link a").href==="https://panel.example:24443/","active LAN port in dashboard link");
     pair.click();
     later(function(){
       check(document.querySelector("#pair-result a").href==="https://panel.example:24443/pair","active LAN port in pairing link");
       output.textContent="PASS";
     });
    });
   });
  });
 }catch(e){output.textContent="FAIL: "+e.message;}
},100);
</script>
"""


def main():
    if not CHROME:
        raise SystemExit("Set PANEL_TEST_CHROME to a Chromium browser executable.")
    source = (ROOT / "index.html").read_text(encoding="utf-8")
    source = source.replace("<script>\n(function", MOCK + "<script>\n(function", 1)
    source = source.replace("  applyColors(); applyTileSize(); updateGreeting();",
        "  window.__panelTest={layout:layout,greeting:greetingForHour,time:timeLabel,refresh:refresh,poll:pollState,wake:refreshAfterWake,sleep:sleep};\n"
        "  applyColors(); applyTileSize(); updateGreeting();", 1)
    dashboard = source.replace("</body>", CHECKS + "</body>")
    recovery = source.replace("</body>", RECOVERY_CHECKS + "</body>")
    light_fixture = r"<script>fixtures[0].kind='light';fixtures[0].state='on';fixtures[0].brightness=10;fixtures[0].brightnessConfigured=true;fixtures[0].controls=[{id:'cap_rgb',label:'Color',type:'color',value:'#0a141e',enabled:true}];</script>"
    layout = source.replace("<script>\n(function", light_fixture + "<script>\n(function", 1)
    layout = layout.replace("</body>", LAYOUT_COLOR_CHECKS + "</body>")
    wizard = (ROOT / "wizard.html").read_text(encoding="utf-8")
    wizard = wizard.replace("<script>\n(function", WIZARD_MOCK + "<script>\n(function", 1)
    wizard = wizard.replace("</body>", WIZARD_CHECKS + "</body>")
    resize = source.replace("</body>", RESIZE_CHECKS + "</body>")
    height_snap = source.replace("<script>\n(function", """<script>
for(var index=0;index<3;index++){
  fixtures[index].kind="scene";
  fixtures[index].actions=[{id:"run",enabled:true}];
}
fixtures[3].kind="media";
fixtures[3].actions=["on","off","play","pause","stop"].map(function(id){return {id:id,enabled:true};});
localStorage.setItem("home-panel-settings-v1",JSON.stringify({tileSize:125,
  sizes:{t0:{height:137},t1:{height:155},t2:{height:137},t3:{height:250}}}));
</script><script>\n(function""", 1)
    height_snap = height_snap.replace("</body>", HEIGHT_SNAP_CHECKS + "</body>")
    placement = source.replace("<script>\n(function", """<script>
fixtures[9].group="Other room";
fixtures.push({id:"t10",name:"Tile 10",group:"Home",kind:"switch",state:"off",actions:fixtures[0].actions});
fixtures.push({id:"t11",name:"Tile 11",group:"Home",kind:"switch",state:"off",actions:fixtures[0].actions});
localStorage.setItem("home-panel-settings-v1",JSON.stringify({sizes:{t2:{width:1,height:430}}}));
</script><script>\n(function""", 1)
    placement = placement.replace("</body>", PLACEMENT_AND_BUTTON_CHECKS + "</body>")
    responsive_insert = source.replace("<script>\n(function", """<script>
fixtures[4]={id:"weather",name:"Home",group:"Home",kind:"weather",state:"partlycloudy",actions:[],
  weather:{temperature:28.6,unit:"°C",forecast:true}};
localStorage.setItem("home-panel-settings-v1",JSON.stringify({
  tileSize:125,order:["weather","t0","t1"],sizes:{weather:{width:3}},
  positions:{t0:{group:"Home",x:1,y:0},t1:{group:"Home",x:1,y:96},
    number:{group:"Home",x:1,y:0,columns:2}}
}));
</script><script>\n(function""", 1)
    responsive_insert = responsive_insert.replace("</body>", RESPONSIVE_INSERT_CHECKS + "</body>")
    saved = source.replace("<script>\n(function", """<script>
localStorage.setItem("home-panel-settings-v1", JSON.stringify({sizes:{t2:{width:2,height:400}},tileSize:100,
  positions:{t0:{group:"Home",x:0.38,y:410}},tiles:{t0:{actionOrder:["off","on"]}}}));
</script><script>\n(function""", 1)
    saved = saved.replace("</body>", """<script>
setTimeout(function () {
  var shell=document.querySelector(".shell"), tv=document.querySelector(".tile.media"), card=document.querySelector(".tile");
  shell.style.maxWidth="none";shell.style.width="660px";window.__panelTest.layout();
  var out=document.createElement("pre");out.id="browser-test-result";
  out.textContent=tv && tv.offsetWidth>1.9*card.offsetWidth && tv.offsetHeight>=400 &&
    parseFloat(card.style.top)===410 && Math.abs(parseFloat(card.style.left)-2*card._layoutStep)<.01 &&
    card.querySelector(".actions button").textContent==="Off" && window.testPosts.length===0 ?
      "PASS" : "FAIL: saved size, placement and button order startup";
  document.body.appendChild(out);
},150);
</script></body>""")
    weather = source.replace("<script>\n(function", """<script>
fixtures[4]={id:"weather",name:"Home",group:"Home",kind:"weather",state:"partlycloudy",actions:[],
  weather:{temperature:30.6,unit:"°C",forecast:true}};
fixtures[0].kind="light";fixtures[0].state="on";
fixtures[0].controls=[{id:"cap_rgb",label:"Color",type:"color",value:"#fab123",enabled:true}];
localStorage.setItem("home-panel-settings-v1",JSON.stringify({tileSize:100,tiles:{t0:{
  icon:"⏻",swatchSize:24,presentation:{on:{mode:"icon",icon:"⏻",iconSize:32},off:{mode:"icon",icon:"○",iconSize:24}}
}}}));
</script><script>\n(function""", 1)
    weather = weather.replace("</body>", """<script>
setTimeout(function () {
  var out=document.createElement("pre");out.id="browser-test-result";document.body.appendChild(out);
  function check(ok,message){if(!ok)throw Error(message);}
  var card=document.querySelector(".tile.weather"), light=document.querySelector(".tile.light");
  var shell=document.querySelector(".shell"), forecast=card.querySelector(".weather-forecast");
  shell.style.maxWidth="none";shell.style.width="660px";window.__panelTest.layout();
  try {
    check(card.querySelector(".state").textContent==="Partly cloudy" &&
      card.querySelector(".weather-temp").textContent==="30.6 °C","compact current weather");
    check(forecast.hidden && window.forecastReads===0,"no forecast when compact");
    var powerIcon=light.querySelector(".action-icon.power-symbol");
    check(powerIcon && powerIcon.style.fontSize==="32px" && powerIcon.offsetWidth===32 &&
      powerIcon.textContent==="" && getComputedStyle(powerIcon,":after").content!=="none",
      "standard power icon renders without a glyph and keeps saved size");
    check(!!light.querySelector(".tile-icon.power-symbol"),"saved tile icon uses the same shape");
    light.querySelector(".tile-disclosure").click();window.__panelTest.layout();
    check(light.querySelector(".lamp-swatch-fill").offsetWidth===24 &&
      light.querySelector(".lamp-swatch").offsetWidth>=44,"saved swatch size and touch area");
    document.getElementById("settings-open").click();document.getElementById("layout-open").click();
    card.querySelector(".drag-handle").click();document.getElementById("layout-resize").click();
    var select=document.getElementById("layout-width");
    select.value="2";select.dispatchEvent(new Event("change"));
    document.getElementById("layout-done").click();window.__panelTest.layout();
    setTimeout(function () {
      try {
        check(!forecast.hidden && forecast.querySelectorAll(".weather-day").length===2,"wide daily forecast");
        check(window.forecastReads===1 && window.testPosts.length===0,"no writes and one forecast read");
        shell.style.width="165px";window.__panelTest.layout();
        check(forecast.hidden,"forecast hides when the display narrows");
        out.textContent="PASS";
      }catch(error){out.textContent="FAIL: "+error.message;}
    },120);
  }catch(error){out.textContent="FAIL: "+error.message;}
},150);
</script></body>""")
    icon_picker = source.replace("</body>", """<script>
setTimeout(function () {
  var out=document.createElement("pre");out.id="browser-test-result";document.body.appendChild(out);
  function check(ok,message){if(!ok)throw Error(message);}
  function choose(field,value){field.value=value;field.dispatchEvent(new Event("change"));}
  try {
    document.getElementById("settings-open").click();
    var settings=document.querySelector(".settings-tile");
    settings.querySelector("[aria-expanded]").click();
    var picker=settings.querySelector('select[aria-label="Tile 0 tile icon"]');
    var values=Array.from(picker.options,function(option){return option.value;});
    check(values.length===new Set(values).size && values.length>=50,"at least 50 distinct icons");
    check(values.indexOf("⏻")>=0 && values.indexOf("joystick")>=0 && values.indexOf("standby")>=0,
      "original power, joystick and standby are selectable");
    choose(picker,"joystick");
    check(picker.nextSibling.querySelector("svg path"),"selected icon preview renders");
    choose(settings.querySelector(".all-button-mode"),"icon");
    choose(settings.querySelector('select[aria-label="Button icon"]'),"standby");
    document.getElementById("settings-close").click();
    var saved=JSON.parse(localStorage.getItem("home-panel-settings-v1")).tiles.t0;
    check(saved.icon==="joystick" && saved.presentation.on.icon==="standby","both choices saved");
    var tile=document.querySelector(".tile");
    check(tile.querySelector(".tile-icon svg path") && tile.querySelector(".action-icon svg path"),
      "tile and action icons both render");
    check(window.testPosts.length===0,"changing icons sends no device commands");
    out.textContent="PASS";
  }catch(error){out.textContent="FAIL: "+error.message;}
},150);
</script></body>""")
    power = source.replace("<script>\n(function", """<script>
fixtures[0].kind="outlet";fixtures[0].state="on";fixtures[0].reason="PC is online";
</script><script>\n(function""", 1)
    power = power.replace("</body>", """<script>
setTimeout(function () {
  var out=document.createElement("pre");out.id="browser-test-result";document.body.appendChild(out);
  var off=document.querySelectorAll(".tile.outlet .actions button")[1], dialogs=[];
  window.confirm=function(value){dialogs.push(value);return dialogs.length>1;};
  if(!off || off.disabled){out.textContent="FAIL: online outlet off disabled";return;}
  off.click();
  if(window.testPosts.length || !/PC is online/.test(dialogs[0])){
    out.textContent="FAIL: cancellation or online warning";return;
  }
  off.click();
  setTimeout(function(){
    out.textContent=window.testPosts.length===1 && window.testPosts[0].action==="off" &&
      window.testPosts[0].confirmation==="test" ? "PASS" : "FAIL: expected one confirmed Off";
  },120);
},150);
</script></body>""")
    for name, content in (("dashboard", dashboard), ("reconnect and session recovery", recovery),
                          ("layout and color", layout), ("tile resize", resize),
                          ("tile height snap", height_snap),
                          ("free tile placement and button settings", placement),
                          ("responsive weather and insertion", responsive_insert),
                          ("saved tile size, placement and button order", saved), ("weather and icon sizing", weather),
                          ("expanded icon picker", icon_picker),
                          ("protected outlet confirmation", power), ("wizard", wizard)):
      with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        page = Path(tmp) / "test.html"
        page.write_text(content, encoding="utf-8")
        command = [CHROME, "--headless", "--disable-gpu", "--no-first-run",
                   "--disable-background-networking", "--user-data-dir=" + str(Path(tmp) / "profile"),
                   "--virtual-time-budget=2500", "--dump-dom", page.as_uri()]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=45,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        marker = '<pre id="browser-test-result">'
        if marker not in result.stdout:
            raise SystemExit("Browser did not complete checks: " + result.stderr[-800:])
        value = result.stdout.split(marker, 1)[1].split("</pre>", 1)[0]
        print("Browser checks", name + ":", value)
        if value != "PASS": raise SystemExit(1)


if __name__ == "__main__":
    main()
