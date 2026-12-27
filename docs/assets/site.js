
(function(){
  "use strict";
  var grid = document.getElementById("grid");
  if(!grid) return;
  var cards = [].slice.call(grid.querySelectorAll(".card"));
  var countEl = document.getElementById("dealCount");
  var totalEl = document.getElementById("dealTotal");
  var state = {filter:"all", plat:"all", sort:"rec", q:"", prange:"all", fav:false};

  // 화면 약 900px 전부터 미리 불러오기
  function loadImage(img){
    if(!img.dataset.src) return;
    img.loading = "eager";
    if(img.dataset.srcset) img.srcset = img.dataset.srcset;
    img.src = img.dataset.src;
    delete img.dataset.src;
    if(imageObserver) imageObserver.unobserve(img);
  }
  var imageObserver = 'IntersectionObserver' in window ? new IntersectionObserver(function(entries){
    entries.forEach(function(entry){ if(entry.isIntersecting) loadImage(entry.target); });
  }, {rootMargin:"900px 0px", threshold:0}) : null;
  var deferredImages = [].slice.call(document.querySelectorAll('img[data-src]'));
  deferredImages.forEach(function(img){ if(imageObserver) imageObserver.observe(img); else loadImage(img); });

  // 이미지 로드 실패 시 안내 표시 (카드가 빈칸으로 남지 않게)
  // 주의: 아직 화면 밖이라 data-src 만 가진 이미지는 실패가 아니다.
  function markBroken(img){
    if(!img.src || img.dataset.src) return;
    var box = img.closest(".thumb, .fimg, .rrow");
    if(box) box.classList.add("img-broken");
  }
  document.addEventListener("error", function(e){
    var t = e.target;
    if(t && t.tagName === "IMG") markBroken(t);
  }, true);
  document.addEventListener("load", function(e){
    var t = e.target;
    if(!t || t.tagName !== "IMG") return;
    var box = t.closest(".img-broken");
    if(box && t.naturalWidth > 0){ box.classList.remove("img-broken"); t.removeAttribute("aria-hidden"); }
  }, true);
  function sweepBroken(){
    [].slice.call(document.querySelectorAll("img")).forEach(function(img){
      if(img.dataset.src || !img.src) return;
      if(img.complete && img.naturalWidth === 0) markBroken(img);
    });
  }
  window.addEventListener("load", sweepBroken);
  function prioritizeVisible(){
    var visible = cards.filter(function(card){ return card.style.display !== "none"; });
    [].slice.call(grid.querySelectorAll('.card')).filter(function(card){return card.style.display !== "none";}).slice(0,8).forEach(function(card){
      card.querySelectorAll('img[data-src]').forEach(loadImage);
    });
    visible.forEach(function(card){card.querySelectorAll('img[data-src]').forEach(function(img){
      var rect=img.getBoundingClientRect();
      if(rect.top < window.innerHeight+900 && rect.bottom > -900) loadImage(img);
    });});
  }

  // 상단 카테고리 링크는 서버에서 실제 cat-*.html 로 렌더링한다(크롤 경로 확보).

  var noResult = document.getElementById("noResult");
  var ranksSec = document.getElementById("ranks");
  // TOP 3 섹션에 오른 상품은 data-top3="1" 로 표시되어 기본 목록에서 빠진다.
  // 기본 화면(검색·필터 없음)에서는 TOP 3 섹션에 오른 상품을 본 목록에서 빼서
  // 같은 상품이 두 번 보이지 않게 한다. 검색·필터를 걸면 TOP 3 섹션을 숨기고
  // 해당 상품도 조건에 맞으면 목록에 다시 보여준다.
  function isDefaultView(){
    // '가격 하락순' 정렬은 실제로 내려간 상품을 보려고 누르는 것이다. 이때 TOP 3 섹션에
    // 오른 상품까지 목록에서 빼면 정작 내려간 상품이 전부 가려지고 하락 0원인
    // 상품만 남는다 → '가격 하락순' 정렬에서는 TOP 3 중복 제거를 하지 않는다(섹션은 숨김).
    return state.filter === "all" && state.plat === "all" && state.prange === "all" && !state.q && !state.fav
      && state.sort !== "drop";
  }
  function apply(){
    var shown = 0;
    var plain = isDefaultView();
    cards.forEach(function(c){
      var okCat = state.filter === "all" || c.dataset.cat === state.filter;
      var okPlat = state.plat === "all" || c.dataset.plat === state.plat;
      var okPrice = state.prange === "all" || (function(){
        var t = state.prange.split("-"), mn = +t[0], mx = +t[1], v = +c.dataset.price || 0;
        // 가격 미상(빈값·0) 상품은 어떤 가격대에도 넣지 않는다 (호텔이 '1만원 이하'에 뜨던 버그)
        if (!(v > 0)) return false;
        return v >= mn && (mx === 0 || v < mx);
      })();
      var okQ = !state.q || (c.querySelector(".ctitle").textContent + " " + (c.dataset.cat||"")).toLowerCase().indexOf(state.q) > -1;
      var okFav = !state.fav || !!(window.__deuktemFavs && window.__deuktemFavs[c.dataset.favid]);
      var show = okCat && okPlat && okQ && okPrice && okFav && !(plain && c.dataset.top3 === "1");
      c.style.display = show ? "" : "none";
      if(show) shown++;
    });
    var key = state.sort;
    var sorted = cards.slice().sort(function(a,b){
      if(key === "price") return ((+a.dataset.price) || Infinity) - ((+b.dataset.price) || Infinity);
      if(key === "ts") return (b.dataset.ts||"").localeCompare(a.dataset.ts||"");
      if(key === "rec"){
        // data-rec 은 서버(build.py rec_score)가 계산한 추천 점수다. 점수가 같으면
        // 서버와 같은 문턱으로 관측 하락분 → 낮은 가격 → 최근 수집 순을 본다.
        var dr = (parseFloat(b.dataset.rec)||0) - (parseFloat(a.dataset.rec)||0);
        if(dr) return dr;
        var dda = (parseFloat(b.dataset.dropamt)||0) - (parseFloat(a.dataset.dropamt)||0);
        if(dda) return dda;
        return ((+a.dataset.price) || Infinity) - ((+b.dataset.price) || Infinity);
      }
      // data-drop 은 우리가 관측한 최고가 대비 실제 하락률이다(정가 대비 할인율과 별개, 가격이 오른 상품은 0).
      var dd = (parseFloat(b.dataset.drop)||0) - (parseFloat(a.dataset.drop)||0);
      if(dd) return dd;
      return (parseFloat(b.dataset.dropamt)||0) - (parseFloat(a.dataset.dropamt)||0) || ((+a.dataset.price) || Infinity) - ((+b.dataset.price) || Infinity);
    });
    sorted.forEach(function(c){ grid.appendChild(c); });
    // 건수는 '아래 목록에 실제로 보이는 카드 수'와 맞춘다. TOP 3 섹션까지 합친 전체 수는
    // 따로 보여준다(기본 화면에서만) — 예전에는 합계를 목록 건수 자리에 넣어 숫자가 어긋났다.
    countEl.textContent = shown + "건";
    if(totalEl){
      totalEl.hidden = !plain || cards.length === shown;
      totalEl.textContent = " · 전체 " + cards.length + "건";
    }
    if(ranksSec) ranksSec.style.display = plain ? "" : "none";
    if(noResult){ noResult.hidden = shown !== 0; grid.style.display = shown === 0 ? "none" : ""; }
    prioritizeVisible();
    syncUrl();
  }

  document.querySelectorAll("#catFilters button").forEach(function(b){
    b.addEventListener("click", function(){
      document.querySelectorAll("#catFilters button").forEach(function(x){ x.setAttribute("aria-pressed","false"); });
      b.setAttribute("aria-pressed","true");
      state.filter = b.dataset.filter; apply();
    });
  });
  document.querySelectorAll("#platFilters button").forEach(function(b){
    b.addEventListener("click", function(){
      document.querySelectorAll("#platFilters button").forEach(function(x){ x.setAttribute("aria-pressed","false"); });
      b.setAttribute("aria-pressed","true");
      state.plat = b.dataset.plat; apply();
    });
  });
  document.querySelectorAll("#priceFilters button").forEach(function(b){
    b.addEventListener("click", function(){
      document.querySelectorAll("#priceFilters button").forEach(function(x){ x.setAttribute("aria-pressed","false"); });
      b.setAttribute("aria-pressed","true");
      state.prange = b.dataset.prange; apply();
    });
  });
  document.querySelectorAll(".sortbox button").forEach(function(b){
    b.addEventListener("click", function(){
      document.querySelectorAll(".sortbox button").forEach(function(x){ x.setAttribute("aria-pressed","false"); });
      b.setAttribute("aria-pressed","true");
      state.sort = b.dataset.sort; apply();
    });
  });
  document.getElementById("q").addEventListener("input", function(e){
    state.q = e.target.value.trim().toLowerCase(); apply();
  });

  // 공유·찜은 site.js 공통 코드가 처리한다 (토스트 포함)
  var favFilterBtn=document.getElementById("favFilter");
  if(favFilterBtn) favFilterBtn.addEventListener("click",function(){
    state.fav=!state.fav;
    favFilterBtn.setAttribute("aria-pressed",state.fav?"true":"false");
    apply();
  });
  document.addEventListener("deuktem:favs",function(){ if(state.fav) apply(); });

  // ---- 필터·정렬 상태를 주소에 반영 (?cat=식품&plat=mall:11번가&sort=price&q=물티슈) ----
  // 우리가 다루지 않는 파라미터(utm_* 등)는 그대로 둔다.
  var URL_KEYS = ["cat", "plat", "sort", "price", "q"];
  function syncUrl(){
    if(!history.replaceState) return;
    var p = new URLSearchParams(location.search);
    URL_KEYS.forEach(function(k){ p.delete(k); });
    if(state.filter !== "all") p.set("cat", state.filter);
    if(state.plat !== "all") p.set("plat", state.plat);
    if(state.sort !== "rec") p.set("sort", state.sort);
    if(state.prange !== "all") p.set("price", state.prange);
    if(state.q) p.set("q", state.q);
    var qs = p.toString();
    history.replaceState(null, "", (qs ? "?" + qs : location.pathname) + (location.hash || ""));
  }
  // 주소의 값을 상태에 먼저 채운다. 버튼을 click() 하지 않는다 —
  // 클릭은 apply() 를 불러 syncUrl() 이 아직 읽지 않은 주소를 지워 버린다.
  function readUrl(){
    var p = new URLSearchParams(location.search);
    var keyOf = {cat: "filter", plat: "plat", sort: "sort", price: "prange"};
    var pick = function(sel, attr, key){
      var val = p.get(key);
      if(!val) return;
      var b = document.querySelector(sel + '[' + attr + '="' + CSS.escape(val) + '"]');
      if(!b) return;
      document.querySelectorAll(sel).forEach(function(x){ x.setAttribute("aria-pressed", "false"); });
      b.setAttribute("aria-pressed", "true");
      state[keyOf[key]] = val;
    };
    pick("#catFilters button", "data-filter", "cat");
    pick("#platFilters button", "data-plat", "plat");
    pick(".sortbox button", "data-sort", "sort");
    pick("#priceFilters button", "data-prange", "price");
    var q = (p.get("q") || "").trim();
    if(q){ var inp = document.getElementById("q"); inp.value = q; state.q = q.toLowerCase(); }
  }
  document.addEventListener("click", function(e){
    // 검색 0건 안내의 추천 키워드 → 검색어로 넣고 다시 걸러 보여준다
    var s = e.target.closest("[data-suggest]");
    if(!s) return;
    var inp = document.getElementById("q");
    inp.value = s.dataset.suggest;
    state.q = s.dataset.suggest.toLowerCase();
    apply();
    document.getElementById("deals").scrollIntoView({behavior:"smooth", block:"start"});
  });

  // 시계는 더 이상 돌리지 않는다 — 화면의 시각은 실제 수집 시각(빌드 시각) 고정값이다.
  // 주소를 먼저 읽고 한 번만 적용한다. (예전에는 apply() 가 먼저 돌면서
  // syncUrl() 이 쿼리스트링을 지워 ?q=·?price= 로 들어온 값이 사라졌다)
  readUrl();
  apply();
})();


  (function(){
    var s=document.getElementById('partners'); if(!s) return;
    var b=document.getElementById('lpMore');
    if(b) b.addEventListener('click',function(){
      var open=s.classList.toggle('open');
      b.innerHTML = open ? '제휴몰 접기 ▲' : '전체 제휴몰 펼치기 ▼';
    });
  })();


  // ---- 방문자 카드: 라이브 카운터 동기화 ----
  (function(){
    var $t=document.getElementById('vToday'),$m=document.getElementById('vMonth'),$to=document.getElementById('vTotal');
    function fmt(n){return n.toLocaleString('ko-KR')}
    function set(el,v){if(el&&typeof v==='number'&&isFinite(v))el.textContent=fmt(v)}
    function parseCount(body){
      var live=null;
      try{
        var d=JSON.parse(body),c=null;
        if(d){ if(typeof d.value!=='undefined')c=d.value; else if(d.data&&typeof d.data.count!=='undefined')c=d.data.count; else if(typeof d.count!=='undefined')c=d.count; }
        if(typeof c==='number'||typeof c==='string')live=parseInt(c,10);
      }catch(e){}
      if(live==null){var m=body.replace(/<[^>]*>/g,' ').match(/\d[\d, ]{2,}/); if(m)live=parseInt(m[0].replace(/[^\d]/g,''),10);}
      return live;
    }
    function use(live,base){
      if(live==null||!isFinite(live))return;
      if($to)set($to,live);
      if($t&&base)set($t,Math.max(0,live-base));
    }
    fetch('visitors.json',{cache:'no-store'}).then(function(r){return r.ok?r.json():null}).then(function(hist){
      if(!Array.isArray(hist)||!hist.length)return;
      var base=hist[hist.length-1].total;
      var urls=['https://count.getloli.com/get/@deuktem-doowoki1'];
      (function next(i){
        if(i>=urls.length)return;
        fetch(urls[i],{cache:'no-store'}).then(function(r){return r.text()}).then(function(b){
          var l=parseCount(b); if(l==null)throw 0; use(l,base);
        }).catch(function(){ next(i+1); });
      })(0);
    }).catch(function(){});
  })();


(function(){
  // ---- 토스트 (복사·찜 안내) ----
  function toast(msg){
    var t=document.getElementById("deuktemToast");
    if(!t){ t=document.createElement("div"); t.id="deuktemToast"; t.className="toast"; t.setAttribute("role","status"); document.body.appendChild(t); }
    t.textContent=msg; t.classList.add("show");
    clearTimeout(t._h); t._h=setTimeout(function(){ t.classList.remove("show"); },2200);
  }
  window.__deuktemToast=toast;
  // ---- 공유: 모바일 공유시트(카카오톡 포함) / 데스크톱 링크 복사+토스트 ----
  document.addEventListener("click", function(e){
    var btn=e.target.closest && e.target.closest(".sharebtn,.sharebtn2,.pageshare");
    if(!btn) return;
    e.preventDefault(); e.stopPropagation();
    var name=btn.dataset.shareName||document.title||"득템 특가";
    var url=btn.dataset.shareUrl||location.href;
    var text=(btn.dataset.sharePrice?btn.dataset.sharePrice+" · ":"")+name;
    if(navigator.share){ navigator.share({title:name,text:text,url:url}).catch(function(){}); return; }
    var done=function(){ toast("링크가 복사됐어요. 카카오톡 등에 붙여넣어 공유하세요."); };
    if(navigator.clipboard&&navigator.clipboard.writeText){
      navigator.clipboard.writeText(url).then(done,function(){ window.prompt("링크를 복사하세요",url); });
    }else{ window.prompt("링크를 복사하세요",url); }
  });
  // ---- 찜하기 (이 브라우저에만 저장) ----
  var FKEY="deuktem-favs-v1";
  function loadFavs(){ try{ return JSON.parse(localStorage.getItem(FKEY)||"{}"); }catch(e){ return {}; } }
  function saveFavs(f){ try{ localStorage.setItem(FKEY,JSON.stringify(f)); }catch(e){} }
  window.__deuktemFavs=loadFavs();
  function paintFavs(){
    document.querySelectorAll("[data-fav-id]").forEach(function(btn){
      var on=!!window.__deuktemFavs[btn.dataset.favId];
      btn.setAttribute("aria-pressed",on?"true":"false");
      btn.classList.toggle("on",on);
      btn.textContent=on?"♥ 찜함":(btn.classList.contains("favbtn-lg")?"♡ 찜하기":"♡ 찜");
    });
    var fc=document.getElementById("favCount");
    if(fc) fc.textContent=Object.keys(window.__deuktemFavs).length;
  }
  document.addEventListener("click",function(e){
    var btn=e.target.closest && e.target.closest("[data-fav-id]");
    if(!btn) return;
    e.preventDefault(); e.stopPropagation();
    var id=btn.dataset.favId, favs=window.__deuktemFavs;
    if(favs[id]){ delete favs[id]; toast("찜을 해제했어요."); }
    else{ favs[id]={name:btn.dataset.favName||"",url:btn.dataset.favUrl||"",price:+btn.dataset.favPrice||0,at:Date.now()}; toast("찜했어요. 이 브라우저에만 저장됩니다."); }
    saveFavs(favs); paintFavs();
    document.dispatchEvent(new CustomEvent("deuktem:favs"));
  });
  paintFavs();
  // ---- GA4 끄기/켜기 토글 ----
  document.querySelectorAll("[data-ga-toggle]").forEach(function(btn){
    function paint(){ var off=false; try{ off=localStorage.getItem("deuktem-ga-off")==="1"; }catch(e){}
      btn.textContent=off?"방문 통계(GA4) 다시 켜기":"방문 통계(GA4) 끄기"; btn.setAttribute("aria-pressed",off?"true":"false"); }
    paint();
    btn.addEventListener("click",function(){
      var off=false; try{ off=localStorage.getItem("deuktem-ga-off")==="1"; }catch(e){}
      try{ if(off) localStorage.removeItem("deuktem-ga-off"); else localStorage.setItem("deuktem-ga-off","1"); }catch(e){}
      paint();
      if(off){ toast("방문 통계를 다시 켰어요."); location.reload(); }
      else toast("이 브라우저에서는 방문 통계를 껐어요.");
    });
  });
  // ---- 맨 위로 버튼 + 고정 필터바 오프셋 ----
  var topBtn=document.createElement("button");
  topBtn.type="button"; topBtn.className="totop"; topBtn.textContent="↑ 맨 위로"; topBtn.setAttribute("aria-label","맨 위로 이동");
  topBtn.addEventListener("click",function(){ window.scrollTo({top:0,behavior:"smooth"}); });
  document.body.appendChild(topBtn);
  function onScroll(){ topBtn.classList.toggle("show",window.scrollY>900); }
  window.addEventListener("scroll",onScroll,{passive:true}); onScroll();
  function setHeadH(){ var h=document.querySelector("header.site"); if(h) document.documentElement.style.setProperty("--head-h",h.offsetHeight+"px"); }
  setHeadH(); window.addEventListener("resize",setHeadH);
  // grid 없는 페이지 지연 이미지
  if(!document.getElementById("grid")){
    var ims=[].slice.call(document.querySelectorAll("img[data-src]"));
    if(ims.length){
      var io=("IntersectionObserver" in window)?new IntersectionObserver(function(es){
        es.forEach(function(en){ if(en.isIntersecting){ var im=en.target; if(im.dataset.srcset) im.srcset=im.dataset.srcset; im.src=im.dataset.src; delete im.dataset.src; io.unobserve(im); } });
      },{rootMargin:"500px 0px"}):null;
      ims.forEach(function(im){ if(io) io.observe(im); else { im.src=im.dataset.src; delete im.dataset.src; } });
    }
  }
  // ---- 통합 검색: 더보기 + 종료 아카이브 ----
  var sp=document.getElementById("searchPage");
  if(sp){
    var all=[],shown=80,qInput=document.getElementById("sq"),scount=document.getElementById("scount"),sres=document.getElementById("sresults");
    function fmt(n){ return (n||0).toLocaleString("ko-KR"); }
    function esc(s){ var d=document.createElement("div"); d.textContent=s==null?"":String(s); return d.innerHTML; }
    function render(){
      var q=(qInput.value||"").trim().toLowerCase();
      var parts=q.split(/\s+/).filter(Boolean);
      var maxP=0;
      parts.forEach(function(t){ var m=t.match(/^(\d[\d,]*)(원|원이하|이하)?$/); if(m) maxP=parseInt(m[1].replace(/,/g,""),10); });
      var under10=q.indexOf("1만원 이하")>-1||q.indexOf("만원이하")>-1;
      var rows=all.filter(function(it){
        var price=+it.p||0;
        if(under10&&!(price>0&&price<=10000)) return false;
        if(maxP>0&&!(price>0&&price<=maxP)) return false;
        if(!parts.length) return true;
        var hay=(it.n+" "+it.m+" "+it.c+" "+(price?fmt(price):"가격확인")+(it.e?" 종료":"")).toLowerCase();
        return parts.every(function(t){
          if(t.match(/^(\d[\d,]*)(원|원이하|이하)?$/)) return true;
          if(t==="1만원"||t==="이하") return true;
          return hay.indexOf(t)>-1;
        });
      });
      var endedN=rows.filter(function(r){return r.e;}).length;
      scount.textContent=(q?("'"+q+"' 검색 결과 "+rows.length+"건"):("전체 "+rows.length+"건"))+(endedN?" (종료된 특가 "+endedN+"건 포함)":"");
      if(!rows.length){
        sres.innerHTML='<div class="noresult"><p class="notitle">조건에 맞는 특가가 없습니다.</p><p class="nodesc">검색어를 짧게 줄이거나 다른 말로 바꿔 보세요.</p><div class="suggest"><button type="button" data-sq="">전체 보기</button><button type="button" data-sq="커피">커피</button><button type="button" data-sq="물티슈">물티슈</button><button type="button" data-sq="1만원 이하">1만원 이하</button></div></div>';
        return;
      }
      var html=rows.slice(0,shown).map(function(it){
        var price=+it.p>0?fmt(it.p)+"원":"가격은 판매처에서 확인";
        var badge=(it.r&&it.r>0?'<span class="sbadge">'+Math.round(it.r)+'% 특가</span>':"")+(it.e?'<span class="sbadge ended">종료된 특가</span>':"");
        return '<a class="sres" href="'+esc(it.s)+'?utm_source=deuktem&amp;utm_medium=search">'+
          '<div class="sres-main"><strong>'+esc(it.n)+'</strong><div class="sres-meta"><span>'+esc(it.m)+'</span><span>'+esc(it.c)+'</span>'+badge+'</div></div>'+
          '<div class="sres-price num">'+price+'</div></a>';
      }).join("");
      if(rows.length>shown) html+='<button type="button" class="smore" id="sMore">결과 더 보기 ('+shown+' / '+rows.length+'건)</button>';
      sres.innerHTML=html;
      var more=document.getElementById("sMore");
      if(more) more.addEventListener("click",function(){ shown+=80; render(); });
    }
    function sync(){
      if(!history.replaceState) return;
      var q=(qInput.value||"").trim();
      history.replaceState(null,"",q?("?q="+encodeURIComponent(q)):location.pathname);
    }
    function apply(){ shown=80; render(); sync(); }
    fetch("search.json",{cache:"no-store"}).then(function(r){ return r.ok?r.json():null; }).then(function(d){
      all=(d&&d.items)||[];
      var q0=(new URLSearchParams(location.search).get("q")||"").trim();
      if(q0&&!qInput.value) qInput.value=q0;
      render();
    }).catch(function(){ scount.textContent="검색 데이터를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요."; });
    var timer=null;
    qInput.addEventListener("input",function(){ clearTimeout(timer); timer=setTimeout(apply,80); });
    document.addEventListener("click",function(e){
      var bb=e.target.closest&&e.target.closest("[data-sq]");
      if(!bb) return;
      qInput.value=bb.dataset.sq||"";
      if(!qInput.value) qInput.focus();
      apply();
    });
  }
})();
