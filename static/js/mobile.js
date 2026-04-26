let currentIdx = -1;let songList = []; var lyricsData = []; let currentLang = ""; let currentPath = "";
    let isLyricsExpanded = false; let pollTimer = null; let currentAssetType = "insight";
    let ytCleanupToken = null;
    let keepYoutubeForNextSong = false; // 영상 ended → playNext 시 다음 곡도 유튜브로 이어서 재생
    let isAiProcessing = false; let repeatMode = 0; let fetchCount = 0;
    
    // [V68.0] 싱크 조절용 변수
    var currentSyncOffset = 0.0; 

    // [V64.0] 모바일 동시 터치 및 중복 요청 방지용 컨트롤러
    let assetAbortController = null;
    let lastClickTime = 0;

    // [V80.3] 백그라운드 작업 모니터링
    let activeBackgroundJobs = new Set();
    let bgMonitorTimer = null;

    function registerBackgroundJob(lang) {
        if (!lang) return;
        activeBackgroundJobs.add(lang);
        if (!bgMonitorTimer) bgMonitorTimer = setInterval(monitorBackgroundJobs, 3000);
    }

    function monitorBackgroundJobs() {
        if (activeBackgroundJobs.size === 0) { clearInterval(bgMonitorTimer); bgMonitorTimer = null; return; }
        
        // 현재 곡 경로가 없으면 중단
        if (!currentPath) return;
        const cleanPath = decodeURIComponent(currentPath);
        const encodedPath = encodeURIComponent(cleanPath);

        activeBackgroundJobs.forEach(lang => {
            // 현재 보고 있는 언어라면 여기서 체크 안 함 (check_status가 함)
            // 단, 사용자가 다른 언어로 갔다가 다시 돌아왔는데 isAiProcessing이 false라면? 체크해야 함.
            if (lang === currentLang && isAiProcessing) return;

            fetch(`/api/check_status?path=${encodedPath}&lang=${lang}&_=${Date.now()}`)
                .then(r => r.json())
                .then(d => {
                    if (d.status === 'done') {
                        activeBackgroundJobs.delete(lang);
                        showToast(lang);
                    }
                }).catch(e => activeBackgroundJobs.delete(lang));
        });
    }

    function showToast(lang) {
        const container = document.getElementById('toast-container');
        if (!container) return;
        const el = document.createElement('div');
        el.className = 'toast-msg';
        const langName = getLangName(lang);
        
        // [V80.5] 자동 닫힘 제거 (사용자가 확인할 때까지 유지)
        el.innerHTML = `
            <div onclick="changeLang('${lang}'); this.parentElement.remove();" style="flex:1; cursor:pointer;">
                ✅ ${langName} 번역 완료! <span style="font-size:0.8rem; opacity:0.8;">(보러가기)</span>
            </div>
            <div onclick="this.parentElement.remove()" style="cursor:pointer; padding:0 5px; margin-left:10px; font-weight:bold; font-size:1.2rem; line-height:1; color:#000;" title="닫기">&times;</div>
        `;
        
        container.appendChild(el);
        // setTimeout 제거: 사용자가 직접 닫을 때까지 유지
    }

    function getLangName(l) {
        const map = {'ko':'한국어','en':'English','ja':'日本語','zh':'中国语','fr':'Français','de':'Deutsch','it':'Italiano','es':'Español','pt':'Português'};
        return map[l] || l;
    }

    function isDoubleTap() {
        const now = Date.now();
        if (now - lastClickTime < 300) return true; // 0.3초 이내 재입력은 무시
        lastClickTime = now;
        return false;
    }

    // 메타 다시 가져오기 시 재생 중이면 일시정지 (해당 작업 중에는 재생하지 않음)
    window.pausePlaybackForMetaRefresh = function() {
        const a = document.getElementById('audio-player');
        if (a) a.pause();
    };
    
    // [V52.2] Debugging & Robustness
    window.onerror = function(msg, url, line) { 
        console.error("Global JS Error:", msg, "at line", line);
    };

    // [V73.1] 안전한 이벤트 위임 (텍스트 노드/구형 브라우저 대응)
    function findClosestWithClass(el, selector) {
        if (!el) return null;
        if (el.closest) return el.closest(selector);
        // fallback for older browsers
        while (el && el.nodeType === 1) {
            if (el.matches && el.matches(selector)) return el;
            el = el.parentElement;
        }
        return null;
    }

    document.addEventListener('click', function(e) {
        // text node 클릭 대응
        const rawTarget = (e.target && e.target.nodeType === 3) ? e.target.parentElement : e.target;

        // .song-item 클릭 감지
        const songItem = findClosestWithClass(rawTarget, '.song-item');
        if (songItem) {
            const idx = parseInt(songItem.getAttribute('data-index'));
            if (!isNaN(idx)) playSong(idx);
            return;
        }

        // 앨범 트랙/다른 버전 클릭 감지
        const trackItem = findClosestWithClass(rawTarget, '.album-track-item, .other-version-item');
        if (trackItem) {
            const p = trackItem.getAttribute('data-path');
            const n = trackItem.getAttribute('data-name') || '';
            if (p) playFromPath(p, n);
            return;
        }
    });

    function initSongs() { 
        const items = document.querySelectorAll('.song-item');
        songList = Array.from(items).map(el => ({ 
            path: el.getAttribute('data-path'), 
            name: el.getAttribute('data-name') 
        }));
        console.log("Song list initialized:", songList.length, "songs found.");
        if (currentPath && songList.length) {
            var decodedCurrent = decodeURIComponent(currentPath);
            var idx = songList.findIndex(function(s) { return s.path && decodeURIComponent(s.path) === decodedCurrent; });
            if (idx >= 0) {
                currentIdx = idx;
                items.forEach(function(el, i) { el.classList.toggle('playing', i === idx); el.style.background = ''; });
            }
        }
    }

    function playSong(idx) {
        doYtCleanup();
        if (!songList || songList.length === 0) initSongs();
        if (idx < 0 || idx >= songList.length) {
            console.error("Invalid song index:", idx, "Song list length:", songList.length);
            return;
        }
        currentIdx = idx; currentPath = songList[idx].path; playFromPath(currentPath, songList[idx].name);
        document.querySelectorAll('.song-item').forEach((el, i) => { el.classList.toggle('playing', i === idx); el.style.background = ''; });
        const activeItem = document.getElementById('song-' + idx);
        if (activeItem) setTimeout(function() { activeItem.scrollIntoView({ behavior: 'smooth', block: isLyricsExpanded ? 'start' : 'center' }); }, 300);
    }
    // [볼륨 레벨링] 2.5초 구간 피크 측정 후, 타깃(노멀)에 맞게 gain 적용. 조용한 곡은 올리고, 시끄러운 곡은 내림.
    function ensureLevelingChain(audio) {
        if (window._levelingGainNode) return;
        try {
            const ctx = new (window.AudioContext || window.webkitAudioContext)();
            const source = ctx.createMediaElementSource(audio);
            const gainNode = ctx.createGain();
            const analyser = ctx.createAnalyser();
            analyser.fftSize = 2048;
            source.connect(gainNode);
            gainNode.connect(analyser);
            analyser.connect(ctx.destination);
            gainNode.gain.value = 1;
            window._levelingCtx = ctx;
            window._levelingGainNode = gainNode;
            window._levelingAnalyser = analyser;
            // [Fix] AudioContext는 생성 시 suspended 상태로 시작됨.
            // resume() 없이 재생하면 EQ Interceptor가 노드를 캡처한 후에도
            // 오디오 처리 그래프가 불안정하여 끊김이 발생함.
            ctx.resume().catch(function(e) { console.warn("[Leveling] AudioContext resume failed:", e); });
        } catch (e) { console.warn("[Leveling] Web Audio chain failed:", e); }
    }
    // pathForSave: 저장된 gain이 없을 때 측정 후 서버에 저장할 경로 (선택)
    function scheduleLeveling(pathForSave) {
        if (!window._levelingGainNode || !window._levelingAnalyser) return;
        window._levelingGainNode.gain.value = 1;
        const targetPeakLinear = Math.pow(10, -6 / 20); // 노멀 수준 (-6 dBFS). 시끄러운 곡은 낮추고, 유난히 조용한 곡은 최대 2배까지만 보정
        const maxGain = 2;
        const timer = setTimeout(function measure() {
            try {
                const audio = document.getElementById('audio-player');
                if (audio && audio.paused) return;
                const bufLen = window._levelingAnalyser.fftSize;
                const data = new Uint8Array(bufLen);
                window._levelingAnalyser.getByteTimeDomainData(data);
                let peak = 0;
                for (let i = 0; i < data.length; i++) {
                    const v = Math.abs((data[i] / 128) - 1);
                    if (v > peak) peak = v;
                }
                if (peak > 0.001) {
                    const g = Math.min(maxGain, targetPeakLinear / peak);
                    const ctx = window._levelingCtx;
                    if (ctx && typeof window._levelingGainNode.gain.setTargetAtTime === 'function') {
                        window._levelingGainNode.gain.setTargetAtTime(g, ctx.currentTime, 0.08);
                    } else {
                        window._levelingGainNode.gain.value = g;
                    }
                    // [V100] 측정한 gain을 DB에 저장 (다음 재생부터 즉시 적용, 파일은 수정 안 함)
                    if (pathForSave) {
                        fetch('/api/leveling_gain', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: pathForSave, gain: g }) }).catch(function() {});
                    }
                }
            } catch (e) {}
        }, 2500);
        if (window._levelingTimer) clearTimeout(window._levelingTimer);
        window._levelingTimer = timer;
    }

    function playFromPath(path, name) {
        console.log("Playing:", name, "Path:", path);
        // [유튜브 모드] 레이어 열려 있으면 닫지 않고, 새 곡 유튜브+가사로 전환
        // [V85.0] 곡 변경 시 상태 완전 초기화
        if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
        isAiProcessing = false;

        // [V80.30] 곡 변경 시 언어 설정을 항상 Original로 초기화 (자동 번역 방지)
        currentLang = ""; 
        document.querySelectorAll('.lang-btn').forEach(b => {
            if(b.innerText.trim() === 'Original') b.classList.add('active');
            else b.classList.remove('active');
        });

        currentSyncOffset = 0.0; document.getElementById('sync-val').innerText = "0.0s"; // 초기화
        currentPath = path; document.getElementById('track-title').innerText = "▶ " + name;
        const audio = document.getElementById('audio-player'); 
        
        // [V52.3] Ensure path is properly encoded for the URL
        const encodedPath = encodeURIComponent(decodeURIComponent(path));
        
        // [V70.0 Fix] 곡 변경 시에도 키(Pitch) 초기화 및 캐시 무력화 적용
        currentPitch = 0; // 키 초기화
        const disp = document.getElementById('server-pitch-display');
        if(disp) { disp.innerText = "0"; disp.style.color = "#00d2ff"; }
        
        // 일반 재생(/stream)과 피치 조절(/stream_pitch) 간의 충돌 방지를 위해
        // 곡 변경 시에는 무조건 일반 재생으로 시작하되, 타임스탬프를 붙여서 새 로드 보장
        const streamUrl = `/stream?path=${encodedPath}&_t=${Date.now()}`;
        
        audio.pause();
        audio.crossOrigin = "anonymous"; // [V99.97] Force CORS attribute
        audio.removeAttribute('src');
        audio.load();
        audio.currentTime = 0;
        ensureLevelingChain(audio);
        
        setTimeout(() => {
             audio.src = streamUrl;
             audio.load();
             var ytLayer = document.getElementById('youtube-layer');
             var ytOpen = (ytLayer && ytLayer.style.display === 'block') || keepYoutubeForNextSong;
             if (keepYoutubeForNextSong) keepYoutubeForNextSong = false;
             if (ytOpen) {
                 openYoutube();
             } else {
                 const playPromise = audio.play();
                 if (playPromise !== undefined) {
                     playPromise.catch(e => {
                         console.error("Playback failed:", e);
                         if (audio.src.includes('%25')) {
                            audio.src = `/stream?path=${path}&_t=${Date.now()}`;
                            audio.load();
                            audio.play().catch(err => console.error("Fallback playback failed:", err));
                        }
                     });
                 }
             }
             // [V100] 저장된 레벨링 gain이 있으면 즉시 적용, 없으면 2.5초 측정 후 적용·저장
             fetch(`/api/leveling_gain?path=${encodedPath}`).then(r => r.json()).then(d => {
                 if (d.gain != null && window._levelingGainNode && window._levelingCtx) {
                     var gain = Math.min(2, Math.max(0.01, Number(d.gain)));
                     window._levelingGainNode.gain.setTargetAtTime(gain, window._levelingCtx.currentTime, 0.05);
                 } else {
                     scheduleLeveling(path);
                 }
             }).catch(() => { scheduleLeveling(path); });
        }, 50);
        
        // [V69.0] 화면 즉시 초기화 (잔상 제거)
        document.getElementById('lyrics-content').innerHTML = '<div class="lyric-line status-msg">⏳ 가사를 불러오고 있습니다...</div>';
        
        // [Async Lyrics] 재생 흐름 방해하지 않도록 지연 호출
        setTimeout(() => {
            isAiProcessing = false; lyricsData = []; 
            // [V89.0] 우선 DB 조회 시도 (무조건 검색 X)
            // 가사가 없으면 fetchLyrics 내부에서 자동으로 검색을 트리거함
            fetchLyrics(0, "", false); 
            closeLayer(); closeEditor();
        }, 50);
    }
    function toggleAiPanel() {
        const p = document.getElementById('ai-command-panel');
        p.style.display = p.style.display === 'none' ? 'block' : 'none';
        if(p.style.display === 'block') document.getElementById('ai-instruction').focus();
    }
    
    function requestCustomTranslation() {
        const inst = document.getElementById('ai-instruction').value;
        // [V97.3] 안내 메시지 변경 및 리스닝 모드 명시
        if (!inst && !confirm("별도의 지시사항 없이 AI에게 요청하시겠습니까?")) return;
        fetchLyrics(1, inst, false, false, "listening");
        toggleAiPanel();
    }

    // [V97.3] jobType 파라미터 추가 (listening | translation)
    function fetchLyrics(ai = 0, instruction = "", search = false, postAiAction = false, jobType = "listening") {
        if (!currentPath) return;
        if (ai === 1 && isAiProcessing) return; // 중복 요청 방지

        const lyricsContent = document.getElementById('lyrics-content');
        const cleanPath = decodeURIComponent(currentPath);
        const encodedPath = encodeURIComponent(cleanPath);
        const requestPath = cleanPath; // [Guard] 요청 시점의 경로 저장

        // [Case 1] AI 모드 요청 (ai=1)
        if (ai === 1) {
            isAiProcessing = true;
            registerBackgroundJob(currentLang);
            fetchCount = 0;
            
            // [V84.1] AI 요청 시에도 진행 상황 표시 UI 노출
            lyricsContent.innerHTML = `<div class="lyric-line status-msg" style="text-align:left; padding-left:20px; font-family:monospace; font-size:0.9rem;">
                <div style="color:#00d2ff; font-weight:bold; margin-bottom:10px; font-size:1rem;">🎧 AI 생성 시작...</div>
                <div id="fetch-log"></div>
                <div style="margin-top:15px; text-align:center;">
                    <button class="tiny-btn" style="background:#cc0000; padding:5px 15px;" onclick="abortAiProcess()">⛔ 중단</button>
                </div>
            </div>`;
            showAiOverlayOnYoutubeIfOpen();
            // [V97.3] job_type 파라미터 전달
            fetch(`/api/ai_lyrics_trigger?path=${encodedPath}&lang=${currentLang}&instruction=${encodeURIComponent(instruction)}&job_type=${jobType}`)
                .then(r => r.json())
                .then(data => {
                    if (decodeURIComponent(currentPath) !== requestPath) return; // [Guard]

                    if (data.status === 'started') {
                        // [V84.1] AI는 시간이 걸리므로 폴링 시작
                        pollAiStatus(encodedPath);
                    }
                    else {
                        isAiProcessing = false;
                        clearAiOverlayOnYoutube();
                        alert(data.msg || "AI 요청 실패");
                        // 실패 시 기존 가사라도 다시 불러옴
                        fetchLyrics(0);
                    }
                });
            return; // [Critical] 여기서 함수 종료! 아래 검색 로직으로 떨어지면 안 됨
        } 
        
        // [Case 2] 강제 검색 요청 (search=true)
        if (search) {
            isAiProcessing = true;
            lyricsContent.innerHTML = `<div class="lyric-line status-msg" style="color:#00d2ff;">🔍 실시간 검색 중...</div>`;
            
            // [V84.0] Direct Search 호출
            fetch(`/api/search_lyrics_direct?path=${encodedPath}`)
                .then(r => r.json())
                .then(data => {
                    if (decodeURIComponent(currentPath) !== requestPath) return; // [Guard]

                    isAiProcessing = false;
                    if (data.success) {
                        lyricsData = data.lyrics;
                        renderLyrics();
                        updateLog("✅ 검색 성공!");
                    } else {
                        lyricsContent.innerHTML = `<div class="lyric-line status-msg">❌ ${data.msg}</div>`;
                    }
                })
                .catch(err => {
                    if (decodeURIComponent(currentPath) !== requestPath) return;
                    isAiProcessing = false;
                    lyricsContent.innerHTML = '<div class="lyric-line status-msg">⚠️ 검색 오류</div>';
                });
            return;
        }

        // [Case 3] 일반 데이터 조회 (ai=0, search=false)
        if (!isAiProcessing) {
             // AI 작업 직후가 아닐 때만 "조회 중" 메시지 표시 (화면 깜빡임 방지)
             if (!postAiAction) lyricsContent.innerHTML = '<div class="lyric-line status-msg" style="color:#888;">🔍 데이터 조회 중...</div>';
        }

        fetch(`/song_info?path=${encodedPath}&lang=${currentLang}&_=${Date.now()}`)
            .then(r => r.json())
            .then(data => {
                if (decodeURIComponent(currentPath) !== requestPath) return; // [Guard]

                // Pending 상태 처리 (이미 백그라운드 작업 중일 때)
                if (data.length === 1 && data[0].status === "pending") {
                    isAiProcessing = true;
                    lyricsContent.innerHTML = `<div class="lyric-line status-msg">${data[0].text}</div>`;
                    pollAiStatus(encodedPath);
                    return;
                }

                // [V84.4] 자동 번역 트리거 조건 강화
                const receivedLang = (data.length > 0 && data[0].lang_code) ? data[0].lang_code : '';
                const needsTranslation = currentLang && (receivedLang !== currentLang);

                // [Critical Fix] AI 작업 직후(postAiAction=true)라면, 언어가 달라도 자동 번역을 다시 걸지 않음.
                if (needsTranslation && !isAiProcessing && !postAiAction) {
                     askAiLyrics(); 
                     return;
                }

                isAiProcessing = false;
                lyricsData = data;
                
                if (lyricsData.length === 0) {
                     // [Critical Fix] AI 작업 직후(postAiAction=true)라면, 결과가 없어도 자동 검색을 다시 걸지 않음.
                     if (!search && !postAiAction) {
                         console.log("가사 없음 -> 자동 검색 시작");
                         fetchLyrics(0, "", true);
                     } else {
                         // AI도 실패하고 검색도 실패한 최종 상태
                         const msg = postAiAction ? "⚠️ AI 작업 후에도 데이터를 불러올 수 없습니다." : "❌ 최종적으로 가사를 찾지 못했습니다.";
                         lyricsContent.innerHTML = `<div class="lyric-line status-msg">${msg}</div>`;
                     }
                } else {
                    renderLyrics();
                }
            })
            .catch(err => {
                console.error(err);
                if (decodeURIComponent(currentPath) !== requestPath) return;
                isAiProcessing = false;
                lyricsContent.innerHTML = '<div class="lyric-line status-msg">데이터 조회 실패</div>';
            });
    }

    function abortAiProcess() {
        if(!confirm("진행 중인 AI 작업을 강제로 중단하시겠습니까?")) return;
        
        const cleanPath = decodeURIComponent(currentPath);
        fetch(`/api/cancel_job?path=${encodeURIComponent(cleanPath)}&lang=${currentLang}`);
        
        isAiProcessing = false;
        if(pollTimer) clearTimeout(pollTimer);
        clearAiOverlayOnYoutube();
        const lc = document.getElementById('lyrics-content');
        if (lc) lc.innerHTML = '<div class="lyric-line status-msg" style="color:#ff4444; font-weight:bold;">⛔ 작업이 사용자에 의해 중단되었습니다.</div>';
    }

    function pollAiStatus(encodedPath) {
        // [Guard] 곡이 변경되었으면 폴링 중단
        if (decodeURIComponent(currentPath) !== decodeURIComponent(encodedPath)) {
            if (pollTimer) clearTimeout(pollTimer);
            return;
        }

        // [V66.0] 작업 상태만 가볍게 확인하는 전용 함수
        fetch(`/api/check_status?path=${encodedPath}&lang=${currentLang}&_=${Date.now()}`)
            .then(r => r.json())
            .then(d => {
                if (decodeURIComponent(currentPath) !== decodeURIComponent(encodedPath)) return;

                if (d.status === 'running') {
                    
                    // [V80.8] 폴링 중에도 중단 버튼이 없으면 생성 (Stuck 상황 탈출용)
                    if (!document.getElementById('fetch-log')) {
                        const lyricsContent = document.getElementById('lyrics-content');
                        lyricsContent.innerHTML = `<div class="lyric-line status-msg" style="text-align:left; padding-left:20px; font-family:monospace; font-size:0.9rem;">
                            <div style="color:#00d2ff; font-weight:bold; margin-bottom:10px; font-size:1rem;">🎧 작업 진행 중... (Stuck 감지)</div>
                            <div id="fetch-log"></div>
                            <div style="margin-top:15px; text-align:center;">
                                <button class="tiny-btn" style="background:#cc0000; padding:5px 15px; border:1px solid #ff4444;" onclick="abortAiProcess()">⛔ 작업 강제 중단</button>
                            </div>
                        </div>`;
                    }

                    updateLog(d.message);
                    if (pollTimer) clearTimeout(pollTimer);
                    pollTimer = setTimeout(() => pollAiStatus(encodedPath), 1000);
                } else {
                    // 완료 (done)
                    if (d.result === 'success') {
                        updateLog("✅ 작업이 완료되었습니다. 결과를 불러옵니다...");
                        if (pollTimer) clearTimeout(pollTimer);
                        
                        // [V97.0] 서버가 결과 데이터를 직접 반환한 경우 즉시 렌더링 (DB 재조회 생략)
                        if (d.result_data) {
                            setTimeout(() => {
                                if (decodeURIComponent(currentPath) !== decodeURIComponent(encodedPath)) return;
                                isAiProcessing = false;
                                clearAiOverlayOnYoutube();
                                lyricsData = d.result_data;
                                renderLyrics();
                                var ytLayer = document.getElementById('youtube-layer');
                                var oneLine = ytLayer && ytLayer.style.display === 'block' && document.getElementById('youtube-layer-lyrics-one');
                                if (oneLine && lyricsData && lyricsData.length > 0) {
                                    var first = lyricsData[0];
                                    var txt = first && (first.text != null ? first.text : first.content != null ? first.content : typeof first === 'string' ? first : '');
                                    oneLine.textContent = (txt != null && txt !== '') ? String(txt) : '—';
                                    oneLine.style.display = '';
                                }
                                console.log("[Fast Render] AI results rendered directly from memory.");
                                if (ytLayer && ytLayer.style.display === 'block') {
                                    var tc = document.getElementById('toast-container');
                                    if (tc) {
                                        var t = document.createElement('div');
                                        t.className = 'toast-msg';
                                        t.style.background = '#1a5a1a';
                                        t.textContent = '✅ 가사 표시됨. 영상 바로 아래 한 줄을 확인하세요.';
                                        tc.appendChild(t);
                                        setTimeout(function(){ if (t.parentNode) t.remove(); }, 5000);
                                    }
                                }
                            }, 500);
                            return;
                        }

                        // 기존 Fallback (데이터가 없으면 DB 재조회)
                        setTimeout(() => {
                             if (decodeURIComponent(currentPath) === decodeURIComponent(encodedPath)) {
                                 clearAiOverlayOnYoutube();
                                 // postAiAction = true로 설정하여 재검색/재번역 루프 차단
                                 fetchLyrics(0, "", false, true); 
                             }
                        }, 1500);
                    } else {
                        updateLog("❌ 최종적으로 가사를 찾지 못했습니다.");
                        if (pollTimer) clearTimeout(pollTimer);
                        isAiProcessing = false;
                        clearAiOverlayOnYoutube();
                        // 실패 시에는 서버 재요청 없이 종료 (이미 없다는 걸 알았으므로)
                    }
                }
            })
            .catch(e => {
                if (decodeURIComponent(currentPath) !== decodeURIComponent(encodedPath)) return;
                updateLog("[Warning] 상태 확인 실패, 재시도 중...");
                pollTimer = setTimeout(() => pollAiStatus(encodedPath), 2000);
            });
    }

    function updateLog(msg) {
        const logArea = document.getElementById('fetch-log');
        if (logArea) {
            const lastLog = logArea.lastElementChild;
            if (!lastLog || !lastLog.innerText.includes(msg)) {
                const stepEl = document.createElement('div');
                stepEl.style.marginBottom = "5px";
                stepEl.style.color = "#aaa";
                stepEl.innerHTML = `<span style="color:#555;">▶</span> ${msg}`;
                logArea.appendChild(stepEl);
            }
        }
        const ytLog = document.getElementById('yt-fetch-log');
        if (ytLog) {
            const last = ytLog.lastElementChild;
            if (!last || !last.innerText.includes(msg)) {
                const el = document.createElement('div');
                el.style.marginBottom = "5px";
                el.style.color = "#aaa";
                el.innerHTML = `<span style="color:#555;">▶</span> ${msg}`;
                ytLog.appendChild(el);
            }
        }
    }
    function showAiOverlayOnYoutubeIfOpen() {
        const yt = document.getElementById('youtube-layer');
        if (!yt || yt.style.display !== 'block' || yt.querySelector('.yt-ai-overlay')) return;
        const overlay = document.createElement('div');
        overlay.className = 'yt-ai-overlay';
        overlay.style.cssText = 'position:absolute;top:0;left:0;right:0;bottom:0;z-index:9999;background:transparent;display:flex;align-items:flex-start;justify-content:center;padding:16px;box-sizing:border-box;pointer-events:auto;';
        overlay.innerHTML = '<div class="yt-ai-overlay-card" style="background:rgba(0,0,0,0.75);border-radius:10px;padding:14px 18px;max-width:96%;max-height:70vh;overflow-y:auto;box-shadow:0 4px 20px rgba(0,0,0,0.5);"><div style="color:#00d2ff;font-weight:bold;margin-bottom:10px;font-size:1rem;">🎧 AI 가사 검색 중...</div><div id="yt-fetch-log" style="font-family:monospace;font-size:0.85rem;max-height:40vh;overflow-y:auto;color:#ccc;"></div><button type="button" class="tiny-btn" style="margin-top:12px;background:#cc0000;padding:6px 14px;" onclick="abortAiProcess()">⛔ 중단</button></div>';
        yt.appendChild(overlay);
    }
    function clearAiOverlayOnYoutube() {
        const yt = document.getElementById('youtube-layer');
        const overlay = yt && yt.querySelector('.yt-ai-overlay');
        if (overlay) overlay.remove();
    }
    function renderLyrics() {
        const container = document.getElementById('lyrics-content'); if (isAiProcessing) return;
        if (!lyricsData || lyricsData.length === 0) { container.innerHTML = '<div class="lyric-line status-msg">가사가 없거나 추출에 실패했습니다.</div>'; return; }
        container.innerHTML = '<div style="height:60px;"></div>' + lyricsData.map((l, i) => `<div class="lyric-line" id="line-${i}">${l.text}</div>`).join('') + '<div style="height:100px;"></div>';
        document.getElementById('lyrics-scroll-area').scrollTop = 0;
        // 유튜브 레이어가 열린 상태에서 가사가 나중에 로드된 경우: 한 줄 가사 갱신 + 비디오 timeupdate로 계속 동기화
        const ytLayer = document.getElementById('youtube-layer');
        if (ytLayer && ytLayer.style.display === 'block') {
            const oneLine = document.getElementById('youtube-layer-lyrics-one');
            const vid = document.getElementById('yt-video-player');
            const aud = document.getElementById('audio-player');
            if (oneLine && lyricsData.length) {
                const t = vid ? (vid.currentTime - currentSyncOffset) : (aud ? aud.currentTime - currentSyncOffset : 0);
                const idx = lyricsData.findIndex((l, i) => t >= l.time && (i === lyricsData.length - 1 || t < lyricsData[i + 1].time));
                var showText = (idx >= 0 ? (lyricsData[idx].text || '') : (lyricsData[0] && lyricsData[0].text ? lyricsData[0].text : '—'));
                if (!showText && lyricsData[0] && lyricsData[0].text) showText = lyricsData[0].text;
                oneLine.textContent = showText || '—';
                oneLine.style.display = '';
                if (vid && !vid.dataset.lyricsBound) {
                    vid.dataset.lyricsBound = '1';
                    vid.addEventListener('timeupdate', function() {
                        const one = document.getElementById('youtube-layer-lyrics-one');
                        if (!one || !lyricsData.length) return;
                        const time = vid.currentTime - currentSyncOffset;
                        const i = lyricsData.findIndex((l, j) => time >= l.time && (j === lyricsData.length - 1 || time < lyricsData[j + 1].time));
                        one.textContent = i >= 0 ? (lyricsData[i].text || '') : (lyricsData[0] && lyricsData[0].text ? lyricsData[0].text : '—');
                    });
                }
            }
        }
    }
    function askAiLyrics() { if (currentIdx !== -1) fetchLyrics(1, "", false, false, "translation"); }
    
    // [V97.3] 헤드폰 버튼 전용: 무조건 리스닝(듣기/재생성) 모드 (유튜브 재생 중에도 가사 없을 때 사용)
    function triggerAiListening() {
        if (!currentPath) return;
        var tc = document.getElementById('toast-container');
        if (tc) {
            var t = document.createElement('div');
            t.className = 'toast-msg';
            t.style.background = '#005a9e';
            t.textContent = '🎧 AI 가사 생성 시작... (클릭 인식됨)';
            tc.appendChild(t);
            setTimeout(function(){ if (t.parentNode) t.remove(); }, 2500);
        }
        // currentIdx가 -1이어도 currentPath 있으면 실행 (유튜브 전환 등으로 인덱스 어긋남 방지)
        if (currentIdx === -1 && songList.length) {
            const idx = songList.findIndex(function(s) { return (s.path === currentPath || decodeURIComponent(s.path || '') === decodeURIComponent(currentPath)); });
            if (idx >= 0) currentIdx = idx;
        }
        // [V97.4] 확인 절차 제거 - 즉시 실행 (One-Click Action)
        fetchLyrics(1, "", false, false, "listening");
    }
    window.triggerAiListening = triggerAiListening;
    const audio = document.getElementById('audio-player');
    audio.addEventListener('timeupdate', () => {
        if (!lyricsData.length) return;
        
        // [V68.0] 싱크 오프셋 적용 (가사 매칭 시간 = 현재 재생 시간 - 오프셋)
        // 오프셋이 +0.5(미룸)이면, 가사는 0.5초 늦게 매칭되어야 하므로 현재 시간에서 뺌
        const t = audio.currentTime - currentSyncOffset; 
        
        let idx = lyricsData.findIndex((l, i) => t >= l.time && (i === lyricsData.length - 1 || t < lyricsData[i+1].time));
        if (idx !== -1) {
            document.querySelectorAll('.lyric-active').forEach(el => el.classList.remove('lyric-active'));
            const active = document.getElementById('line-' + idx); if (active) { active.classList.add('lyric-active'); document.getElementById('lyrics-scroll-area').scrollTop = active.offsetTop - 100; }
            const ytLayer = document.getElementById('youtube-layer');
            if (ytLayer && ytLayer.style.display === 'block') {
                const ytActive = document.getElementById('yt-line-' + idx);
                const ytScroll = document.getElementById('youtube-layer-lyrics-scroll');
                if (ytActive) { ytActive.classList.add('lyric-active'); if (ytScroll) ytScroll.scrollTop = Math.max(0, ytActive.offsetTop - 80); }
            }
        }
    });
    audio.addEventListener('ended', () => { if (repeatMode === 1) playSong(currentIdx); else playNext(); });
    function changeLang(l) {
        // [V80.2] 언어 변경 시 이전 AI 작업 상태 강제 해제 (UI 잠금 방지)
        if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
        isAiProcessing = false;
        // 유튜브 레이어 열린 상태에서도 언어만 바꾸면 가사만 해당 언어로 갱신 (유튜브는 유지)

        currentLang = l;
        const btns = document.querySelectorAll('.lang-btn');
        btns.forEach(btn => {
            const onClick = btn.getAttribute('onclick');
            // [V53.6] More robust matching for language buttons
            if (onClick && onClick.includes(`'${l}'`)) {
                btn.classList.add('active');
            } else {
                btn.classList.remove('active');
            }
        });
        
        // [V84.1] 언어 변경 후 즉시 조회 (AI 요청 아님)
        // 만약 '번역하기(AI)' 버튼을 누른 게 아니라 단순히 언어 탭을 바꾼 거라면 조회만 시도.
        // AI 번역은 사용자가 '지시(Prompt)' 버튼이나 별도의 'AI 번역' 액션을 했을 때 수행됨.
        // 하지만 기존 UI에서는 언어 탭 누르면 없으면 번역할까요? 묻거나 자동 번역이었음.
        // 여기서는 일단 '조회'를 시도하고, 없으면 빈 화면(또는 원문)이 나올 것임.
        fetchLyrics(0); 
        
        if (document.getElementById('layer').style.display === 'block') refreshAsset(false); 
    }
    function toggleViewMode() {
        const contentArea = document.getElementById('content-area'), playerContainer = document.getElementById('player-container');
        if (!isLyricsExpanded) {
            contentArea.style.height = '90px';
            playerContainer.style.height = 'calc(100vh - 140px)';
            isLyricsExpanded = true;
            var activeItem = document.getElementById('song-' + currentIdx);
            if (activeItem) setTimeout(function() { activeItem.scrollIntoView({ behavior: 'smooth', block: 'start' }); }, 100);
        } else {
            contentArea.style.height = 'calc(100vh - 310px)';
            playerContainer.style.height = '260px';
            isLyricsExpanded = false;
        }
    }
    function refreshAsset(force = true) {
        if (isDoubleTap()) return; // 동시 터치 방지
        
        // [V64.0] 이전 요청이 진행 중이면 취소 (네트워크 자원 낭비 방지)
        if (assetAbortController) assetAbortController.abort();
        assetAbortController = new AbortController();
        const signal = assetAbortController.signal;

        let baseUrl = "";
        let typeName = "정보";
        if (currentAssetType === "album_info") { baseUrl = "/get_album_info"; typeName = "앨범 정보"; }
        else if (currentAssetType === "insight") { baseUrl = "/get_song_insight"; typeName = "곡 해설"; }
        else if (currentAssetType === "artist_info") { baseUrl = "/get_artist_info"; typeName = "아티스트 정보"; }
        
        const cleanPath = decodeURIComponent(currentPath);
        // [V94.0] 해설/정보는 'Original' 슬롯에 한글로 저장 (사용자 요청: 오리지날=한글)
        const assetLang = (currentAssetType === "album_info" || currentAssetType === "insight" || currentAssetType === "artist_info") ? "" : currentLang;
        let url = `${baseUrl}?path=${encodeURIComponent(cleanPath)}&lang=${assetLang}`;
        
        const resText = document.getElementById('result_text');
        if (force) { 
            url += "&refresh=1"; 
            resText.innerHTML = `<div style="color:#00d2ff; font-weight:bold;">
                <div style="margin-bottom:8px;">🚀 AI 전문가가 ${typeName}를 심층 분석하고 있습니다...</div>
                <div style="font-size:0.85rem; color:#888;">(인터넷 검색 및 데이터 정제 단계 진행 중)</div>
            </div>`;
        } else { 
            resText.innerHTML = `<div style="color:#00d2ff;">
                <div style="margin-bottom:8px;">⏳ 데이터베이스에서 ${typeName}를 조회하는 중...</div>
            </div>`;
        }

        fetch(url, { signal }).then(r => r.json()).then(d => { 
            assetAbortController = null;
            let content = d.info || d.insight || "데이터가 없습니다.";
            let html = `<div>${content}</div>`;
            if (currentAssetType === "album_info" && d.tracks && d.tracks.length > 0) {
                html += `<div class="track-list-container"><div class="track-list-title">💿 Album Tracks</div>`;
                d.tracks.forEach((t, i) => { 
                    // [V72.2] inline onclick 제거 (문법 오류 방지)
                    const safeName = (t.clean_name || t.title || "").replace(/"/g, "&quot;");
                    const safeUrl = (t.url_path || "");
                    html += `<div class="album-track-item ${t.file_path === decodeURIComponent(currentPath) ? 'current' : ''}" 
                        data-path="${safeUrl}" data-name="${safeName}">
                        <span class="track-num">${i+1}</span><span class="track-title">${t.title}</span></div>`; 
                });
                html += `</div>`;
            }
            if (currentAssetType === "insight" && d.others && d.others.length > 0) {
                html += `<div class="other-versions-container"><div class="other-versions-title">📂 Other versions in your library</div>`;
                d.others.forEach(v => { 
                    const safeName = (v.clean_name || v.title || "").replace(/"/g, "&quot;");
                    const safeUrl = (v.url_path || "");
                    html += `<div class="other-version-item" 
                        data-path="${safeUrl}" data-name="${safeName}">
                        <div>${v.title}</div><div class="other-version-info">Album: ${v.album}</div></div>`; 
                });
                html += `</div>`;
            }
            document.getElementById('result_text').innerHTML = html;
        }).catch(err => {
            if (err.name === 'AbortError') {
                console.log('이전 요청이 취소되었습니다.');
            } else {
                console.error("Fetch Error:", err);
                assetAbortController = null;
            }
        });
    }
    function toggleAlbumView() { currentAssetType = "album_info"; document.getElementById('layer').style.display = 'block'; refreshAsset(false); }
    function doYtCleanup() {
        if (!ytCleanupToken) return;
        const token = ytCleanupToken;
        ytCleanupToken = null;
        fetch('/api/yt_cleanup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token }) }).catch(() => {});
    }
    var ytCloseBtnHtml = '<button type="button" onclick="closeYoutube()" style="position:absolute;top:8px;right:8px;z-index:11;background:rgba(0,0,0,0.7);color:#fff;border:1px solid #666;border-radius:6px;padding:6px 12px;cursor:pointer;font-size:0.9rem;">✕ 유튜브 닫기</button>'
        + '<button type="button" onclick="replaceFileWithYt()" style="position:absolute;top:8px;left:8px;z-index:11;background:rgba(255,120,0,0.85);color:#fff;border:none;border-radius:6px;padding:6px 14px;cursor:pointer;font-size:0.9rem;">🔧 이 곡으로 교체</button>';
    function openYoutube() {
        if (!currentPath) return;
        if (!isLyricsExpanded) toggleViewMode();
        doYtCleanup();
        const cleanPath = decodeURIComponent(currentPath);
        const encodedPath = encodeURIComponent(cleanPath);
        const ytLayer = document.getElementById('youtube-layer');
        ytLayer.innerHTML = '<div class="youtube-layer-video" style="position:relative;">' + ytCloseBtnHtml + '<div class="lyric-line status-msg" style="display:flex;align-items:center;justify-content:center;min-height:180px;gap:10px;color:#8ac;"><span style="font-size:1.5rem;">⏳</span><span>유튜브 영상 다운로드 중…</span></div></div>';
        ytLayer.style.display = 'block';
        var audio = document.getElementById('audio-player');
        if (audio) audio.pause();
        fetch(`/get_youtube_video?path=${encodedPath}`).then(r => r.json()).then(data => {
            var hasVideo = !!(data.video_url || (data.html && data.html.length > 0));
            var isDownloadMode = !!(data.video_url && data.cleanup_token);
            if (isDownloadMode) ytCleanupToken = data.cleanup_token;
            var videoHtml = '';
            if (data.video_url && data.cleanup_token) {
                videoHtml = '<div class="youtube-layer-video" style="position:relative;">' + ytCloseBtnHtml + '<video id="yt-video-player" src="' + data.video_url + '" controls playsinline autoplay></video></div>';
            } else if (data.html) {
                videoHtml = '<div class="youtube-layer-video" style="position:relative;">' + ytCloseBtnHtml + data.html + '</div>';
            } else {
                ytLayer.innerHTML = '<div class="youtube-layer-video" style="position:relative;">' + ytCloseBtnHtml + '<div class="lyric-line status-msg" style="text-align:center;padding:24px;">' + (data.error || '영상을 불러올 수 없습니다.') + '<br><span style="font-size:0.85em;color:#8a8;">잠시 후 오디오 재생으로 전환됩니다.</span></div></div>';
                setTimeout(closeYoutube, 2500);
                return;
            }
            var html = videoHtml;
            if (lyricsData && lyricsData.length > 0) {
                html += '<div id="youtube-layer-lyrics-one" class="youtube-layer-lyrics-one">—</div>';
            } else {
                html += '<div id="youtube-layer-lyrics-one" class="youtube-layer-lyrics-one">가사 없음 · 🎧 버튼을 누르면 AI가 가사를 써줍니다</div>';
            }
            ytLayer.innerHTML = html;
            var oneLineEl = document.getElementById('youtube-layer-lyrics-one');
            var setOneLine = function(t) {
                if (!oneLineEl || !lyricsData || !lyricsData.length) return;
                var idx = lyricsData.findIndex(function(l, i) { return t >= l.time && (i === lyricsData.length - 1 || t < lyricsData[i+1].time); });
                oneLineEl.textContent = idx >= 0 ? (lyricsData[idx].text || '') : '—';
            };
            var vid = document.getElementById('yt-video-player');
            if (vid) {
                if (lyricsData && lyricsData.length > 0) {
                    vid.addEventListener('timeupdate', function() {
                        setOneLine(vid.currentTime - currentSyncOffset);
                    });
                }
                vid.addEventListener('ended', function() {
                    keepYoutubeForNextSong = true;
                    playNext();
                });
                setTimeout(function() { vid.play().catch(function() {}); }, 150);
            } else if (hasVideo && oneLineEl && lyricsData && lyricsData.length > 0 && audio) {
                setOneLine(audio.currentTime - currentSyncOffset);
            }
        }).catch(function() {
            const yt = document.getElementById('youtube-layer');
            if (yt) yt.innerHTML = '<div class="youtube-layer-video" style="position:relative;">' + ytCloseBtnHtml + '<div class="lyric-line status-msg" style="text-align:center;padding:24px;">영상 요청 실패. 네트워크를 확인해 주세요.<br><span style="font-size:0.85em;color:#8a8;">잠시 후 오디오 재생으로 전환됩니다.</span></div></div>';
            setTimeout(closeYoutube, 2500);
        });
    }
    window.replaceFileWithYt = function() {
        if (!currentPath) { alert('재생 중인 곡 경로를 찾을 수 없습니다.'); return; }
        var songName = (document.getElementById('track-title') || {}).textContent || '현재 곡';
        if (!confirm('⚠️ 손상 파일 교체\n\n"' + songName + '"\n\n지금 보고 있는 YouTube 오디오로 파일을 교체합니다.\n원본은 .bak으로 백업됩니다.\n\n계속하시겠습니까?')) return;

        // 교체 중 버튼 비활성화 + 상태 표시
        var replBtn = document.querySelector('[onclick="replaceFileWithYt()"]');
        if (replBtn) { replBtn.textContent = '⏳ 교체 중...'; replBtn.disabled = true; replBtn.style.background = 'rgba(150,150,150,0.85)'; }

        fetch('/api/replace_with_youtube', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({file_path: decodeURIComponent(currentPath)})
        })
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.ok) {
                if (replBtn) { replBtn.textContent = '✅ 교체 완료 - 재생 전환 중...'; replBtn.style.background = 'rgba(0,180,80,0.85)'; }
                setTimeout(function() {
                    closeYoutube();
                    // 교체된 파일로 src 재로드 후 재생
                    var audio = document.getElementById('audio-player');
                    if (audio && audio.src) {
                        var src = audio.src;
                        audio.pause();
                        audio.src = '';
                        audio.load();
                        setTimeout(function() { audio.src = src; audio.load(); audio.play().catch(function(){}); }, 300);
                    }
                }, 1500);
            } else {
                if (replBtn) { replBtn.textContent = '❌ ' + (data.error || '실패'); replBtn.style.background = 'rgba(200,0,0,0.85)'; replBtn.disabled = false; }
            }
        })
        .catch(function() {
            if (replBtn) { replBtn.textContent = '❌ 네트워크 오류'; replBtn.style.background = 'rgba(200,0,0,0.85)'; replBtn.disabled = false; }
        });
    };
    function closeYoutube() {
        doYtCleanup();
        const ytLayer = document.getElementById('youtube-layer');
        ytLayer.innerHTML = '';
        ytLayer.style.display = 'none';
        var audio = document.getElementById('audio-player');
        if (audio && audio.src) audio.play().catch(function() {});
    }
    function toggleInsightView() { currentAssetType = "insight"; document.getElementById('layer').style.display = 'block'; refreshAsset(false); }
    function toggleArtistView() { currentAssetType = "artist_info"; document.getElementById('layer').style.display = 'block'; refreshAsset(false); }
    function toggleEditor() {
        const editor = document.getElementById('lyrics-editor-layer'); 
        editor.style.display = editor.style.display === 'block' ? 'none' : 'block';
        
        if (editor.style.display === 'block') {
            if (!currentPath) {
                alert("선택된 곡이 없습니다. 먼저 곡을 재생해 주세요.");
                editor.style.display = 'none';
                return;
            }
            const cleanPath = decodeURIComponent(currentPath);
            // [V70.0] currentAssetType에 따라 적절한 데이터 요청
            // (기존에는 항상 'lyrics'만 요청했으나 이제는 보고 있는 해설/정보를 요청)
            // 단, 가사창이 닫혀있고 레이어만 떠있는 상태(해설 보기 중)와, 가사창이 열려있는 상태를 구분해야 함.
            // 하지만 currentAssetType 변수가 사용자가 마지막으로 인터랙션한 자산 타입을 담고 있다고 가정.
            // (가사 클릭 시 lyrics, 해설 클릭 시 insight 등으로 변경됨)
            
            // 만약 레이어(해설창)가 닫혀있다면 -> 무조건 'lyrics' 편집으로 간주
            const layer = document.getElementById('layer');
            let targetType = currentAssetType;
            if (layer.style.display === 'none') {
                targetType = 'lyrics';
            }

            // 에디터 타이틀 업데이트
            const titleMap = {
                'lyrics': 'Lyrics',
                'insight': 'Song Insight',
                'album_info': 'Album Info',
                'artist_info': 'Artist Info'
            };
            document.querySelector('#lyrics-editor-layer h3').innerText = `Edit Info & ${titleMap[targetType] || 'Content'}`;
            
            // [V74.0] Placeholder 업데이트
            const titleInput = document.getElementById('edit-title');
            if (targetType === 'album_info') titleInput.placeholder = "Album Name";
            else if (targetType === 'artist_info') titleInput.placeholder = "Artist Name (Title Ignored)";
            else titleInput.placeholder = "Title";

            fetch(`/get_edit_data?path=${encodeURIComponent(cleanPath)}&lang=${currentLang}&type=${targetType}`).then(r => r.json()).then(d => { 
                document.getElementById('textField').value = d.content; 
                
                // [V56.3] 메타데이터 필드 채우기
                document.getElementById('edit-artist').value = d.artist || "";
                document.getElementById('edit-title').value = d.title || "";
                document.getElementById('edit-master-id').value = d.master_id || ""; // ID 저장
                
                const langSelect = document.getElementById('orig-lang-select');
                if (langSelect) {
                    // [V58.10] 수정: currentLang(보고 있는 가사 언어)이 아니라 source_lang(원본 곡 언어)을 우선 표시
                    langSelect.value = d.source_lang || "";
                }
                
                // 편집 중인 타입을 저장 (저장 시 사용)
                editor.setAttribute('data-editing-type', targetType);
            });
        }
    }
    let chatQueue = [];
    let isProcessingQueue = false;

    function sendUserGuide() {
        var text = document.getElementById('guideText').value; if (!text) return;
        document.getElementById('guideText').value = ""; // 입력창 즉시 비우기
        
        chatQueue.push({
            path: currentPath,
            prompt: text,
            lang: currentLang,
            type: currentAssetType
        });
        
        updateChatUI();
        processChatQueue();
    }

    function updateChatUI() {
        const resText = document.getElementById('result_text');
        const oldPending = document.getElementById('chat-pending');
        if (oldPending) oldPending.remove();

        if (chatQueue.length > 0) {
            const waitCount = chatQueue.length - (isProcessingQueue ? 1 : 0);
            const statusColor = isProcessingQueue ? "#00d2ff" : "#ffa500";
            const statusLabel = isProcessingQueue ? "⚙️ 현재 처리 중" : "🕒 대기 중";
            
            let queueInfo = waitCount > 0 ? `<div style="color:#ffa500; font-size:0.85rem; margin-top:5px;">⏳ 뒤에 ${waitCount}개의 요청이 더 쌓여 있습니다...</div>` : "";
            
            resText.innerHTML += `<div id="chat-pending" style="color:${statusColor}; margin-top:10px; font-weight:bold; border-top:1px dashed #444; padding-top:10px;">
                <div>${statusLabel}: "${chatQueue[0].prompt.substring(0, 20)}..."</div>
                ${queueInfo}
            </div>`;
        }
        
        var container = document.getElementById('layer');
        container.scrollTop = container.scrollHeight;
    }

    function processChatQueue() {
        if (isProcessingQueue || chatQueue.length === 0) return;
        
        isProcessingQueue = true;
        const task = chatQueue[0];
        updateChatUI();

        fetch('/user_guide_chat', { 
            method: 'POST', 
            headers: {'Content-Type': 'application/json'}, 
            body: JSON.stringify(task) 
        }).then(r => r.json()).then(d => { 
            document.getElementById('result_text').innerHTML = d.result; 
            chatQueue.shift(); 
            isProcessingQueue = false;
            if (chatQueue.length > 0) processChatQueue();
            else updateChatUI();
        }).catch(err => {
            isProcessingQueue = false;
            chatQueue.shift();
            document.getElementById('result_text').innerHTML += '<div style="color:#ff4444;">⚠️ 오류 발생. 다음 요청으로 넘어갑니다.</div>';
            processChatQueue();
        });
    }
    function saveEditedLyrics() {
        const text = document.getElementById('textField').value;
        const newArtist = document.getElementById('edit-artist').value;
        const newTitle = document.getElementById('edit-title').value;
        const newOrigLang = document.getElementById('orig-lang-select').value;
        const masterId = document.getElementById('edit-master-id').value;
        
        // 현재 편집 중인 타입 가져오기
        const editor = document.getElementById('lyrics-editor-layer');
        const editingType = editor.getAttribute('data-editing-type') || 'lyrics';

        // 원문 편집 모드인지 확인 (currentLang이 없으면 원문)
        const isOriginal = (currentLang === '' || currentLang === null);
        
        // 저장할 언어 키: 현재 보고 있는 언어
        const saveLang = currentLang;

        fetch('/save_edit_data', { 
            method: 'POST', 
            headers: {'Content-Type': 'application/json'}, 
            body: JSON.stringify({
                path: currentPath, 
                lang: saveLang, 
                content: text,
                type: editingType, // [V70.0] 편집 타입 전송
                artist: newArtist,
                title: newTitle,
                orig_lang: newOrigLang, 
                master_id: masterId,
                is_original: isOriginal
            }) 
        }).then(r => r.json()).then(d => { 
            if(d.success) { 
                closeEditor(); 

                // [FIX] 메타(아티스트/타이틀/언어) 수정 시 플레이리스트 전체를 즉시 갱신하여 화면에 바로 반영되도록 수정
                if (window.refreshListOnly) {
                    window.refreshListOnly();
                } else if (d.updated_name && d.url_path) {
                    updatePlaylistItemName(d.url_path, d.updated_name);
                }

                // [V70.0] 저장 후 갱신 로직 분기
                if (editingType === 'lyrics') {
                    fetchLyrics(); 
                } else {
                    // 해설/정보 창이 열려있다면 갱신
                    if (document.getElementById('layer').style.display === 'block') {
                        refreshAsset(false); // DB에서 다시 로드
                    }
                }
            } 
        });
    }

    // [FIX] 플레이리스트 항목 이름 갱신 헬퍼 (mobile.html SSE 핸들러에서도 호출)
    // DOM(.title span + data-name) + songList 배열 + 하단 track-title 한 번에 갱신
    window.updatePlaylistItemName = function updatePlaylistItemName(urlPath, newName) {
        // 1) DOM: <span class="title"> 텍스트 + data-name 속성
        document.querySelectorAll('.song-item').forEach(el => {
            const elPath = el.getAttribute('data-path') || '';
            if (decodeURIComponent(elPath) === decodeURIComponent(urlPath)) {
                el.setAttribute('data-name', newName);
                const titleSpan = el.querySelector('.title');
                if (titleSpan) titleSpan.textContent = newName;
            }
        });

        // 2) songList 배열 업데이트 (다음 곡 재생 시 표시명에 반영)
        songList.forEach(s => {
            if (decodeURIComponent(s.path || '') === decodeURIComponent(urlPath)) {
                s.name = newName;
            }
        });

        // 3) 현재 재생 중인 곡이면 하단 트랙 타이틀도 갱신
        if (currentPath && decodeURIComponent(currentPath) === decodeURIComponent(urlPath)) {
            const titleEl = document.getElementById('track-title');
            if (titleEl) titleEl.innerText = '▶ ' + newName;
        }
    };

    // [NOTE] SSE 구독은 mobile.html의 startMetaUpdateStream()이 담당.
    // mobile.html SSE 핸들러 → window.updatePlaylistItemName() 호출 → songList·track-title까지 갱신됨.

    // [V68.0] 싱크 조절 관련 함수들
    function toggleSyncPanel() {
        const p = document.getElementById('sync-control-layer');
        p.style.display = (p.style.display === 'flex') ? 'none' : 'flex';
    }
    function adjustClientSync(val) {
        currentSyncOffset += val;
        // 소수점 1자리까지 반올림 (부동소수점 오차 방지)
        currentSyncOffset = Math.round(currentSyncOffset * 10) / 10;
        
        const sign = currentSyncOffset > 0 ? "+" : "";
        document.getElementById('sync-val').innerText = `${sign}${currentSyncOffset.toFixed(1)}s`;
        
        // 즉각 피드백을 위해 active 클래스 제거 (다음 틱에 다시 잡힘)
        document.querySelectorAll('.lyric-active').forEach(el => el.classList.remove('lyric-active'));
    }
    function saveSyncOffset() {
        if (currentSyncOffset === 0) { alert("변경된 싱크 값이 없습니다."); return; }
        if (!confirm(`현재 조절된 싱크(${currentSyncOffset > 0 ? "+" : ""}${currentSyncOffset}초)를 서버에 저장하시겠습니까?\n이 작업은 되돌릴 수 없습니다.`)) return;
        
        fetch('/adjust_sync', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({path: currentPath, lang: currentLang, offset: -currentSyncOffset}) 
            // 주의: 클라이언트에서 '미룸(+)'은 오디오보다 가사가 늦게 나와야 함 -> 타임스탬프를 늘려야 함(+)
            // 로직 검증: 
            // t = currentTime - offset. 
            // offset=+1.0일 때, currentTime=5.0이면 t=4.0. 가사[4.0]이 하이라이트됨.
            // 즉 5초에 4초 가사가 나옴 -> 가사가 1초 느리게 나옴. (맞음)
            // 서버 저장 시: 가사 타임스탬프를 1초 늘려야 함 (+).
            // 즉 offset 그대로 보내면 됨.
            // 아! adjust_sync 함수는 "타임스탬프에 offset을 더함".
            // offset=+1.0이면 타임스탬프가 1초 늘어남 -> 가사가 1초 뒤로 밀림. (맞음)
            // 따라서 currentSyncOffset 그대로 전송.
        }).then(r => r.json()).then(d => {
            if (d.success) {
                alert("싱크가 저장되었습니다.");
                currentSyncOffset = 0; // 저장했으니 오프셋 초기화
                document.getElementById('sync-val').innerText = "0.0s";
                toggleSyncPanel();
                fetchLyrics(); // 변경된 가사 다시 로드
            } else {
                alert("저장 실패: " + d.msg);
            }
        });
    }

    function deleteLyrics() {
        if (!confirm("정말 이 가사를 데이터베이스에서 영구히 삭제하시겠습니까?\\n(연주곡이거나 잘못된 가사일 경우 사용하세요)")) return;
        fetch('/delete_lrc', { 
            method: 'POST', 
            headers: {'Content-Type': 'application/json'}, 
            body: JSON.stringify({path: currentPath, lang: currentLang}) 
        }).then(r => r.json()).then(d => { 
            if(d.success) { 
                closeEditor(); 
                fetchLyrics(); // 새로고침 -> 가사 없음 상태로 변경됨
            } else {
                alert("삭제 중 오류가 발생했습니다.");
            }
        });
    }
    function closeLayer() { document.getElementById('layer').style.display = 'none'; }
    function closeEditor() { document.getElementById('lyrics-editor-layer').style.display = 'none'; }
    function playPrev() { let prevIdx = currentIdx - 1; if (prevIdx < 0) { if (repeatMode === 2) prevIdx = songList.length - 1; else return; } playSong(prevIdx); }
    function playNext() { let nextIdx = currentIdx + 1; if (nextIdx >= songList.length) { if (repeatMode === 2) nextIdx = 0; else return; } playSong(nextIdx); }
    function toggleRepeat(mode) { if (repeatMode === mode) repeatMode = 0; else repeatMode = mode; document.getElementById('repeat-one-btn').classList.toggle('active', repeatMode === 1); document.getElementById('repeat-all-btn').classList.toggle('active', repeatMode === 2); }
    // [V60.0] 아이콘 그룹(fab-group) 드래그 이동 기능
    (function() {
        const fab = document.getElementById('fab-group');
        let isDragging = false;
        let startX, startY, initialRight, initialBottom;

        // 저장된 위치 불러오기
        const savedRight = localStorage.getItem('fab-right');
        const savedBottom = localStorage.getItem('fab-bottom');
        if (savedRight) fab.style.right = savedRight;
        if (savedBottom) fab.style.bottom = savedBottom;

        fab.addEventListener('mousedown', dragStart);
        fab.addEventListener('touchstart', dragStart, { passive: false });

        function dragStart(e) {
            // 버튼 자체를 클릭했을 때는 드래그하지 않음 (이동만)
            if (e.target.classList.contains('floating-btn')) return;
            
            isDragging = true;
            const clientX = e.type === 'touchstart' ? e.touches[0].clientX : e.clientX;
            const clientY = e.type === 'touchstart' ? e.touches[0].clientY : e.clientY;
            
            startX = clientX;
            startY = clientY;
            
            const style = window.getComputedStyle(fab);
            initialRight = parseInt(style.right) || 0;
            initialBottom = parseInt(style.bottom) || 0;
            
            document.addEventListener('mousemove', dragging);
            document.addEventListener('touchmove', dragging, { passive: false });
            document.addEventListener('mouseup', dragEnd);
            document.addEventListener('touchend', dragEnd);
            
            if (e.type === 'touchstart') e.preventDefault();
        }

        function dragging(e) {
            if (!isDragging) return;
            const clientX = e.type === 'touchmove' ? e.touches[0].clientX : e.clientX;
            const clientY = e.type === 'touchmove' ? e.touches[0].clientY : e.clientY;
            
            const dx = startX - clientX;
            const dy = startY - clientY;
            
            fab.style.right = (initialRight + dx) + 'px';
            fab.style.bottom = (initialBottom + dy) + 'px';
            
            if (e.type === 'touchmove') e.preventDefault();
        }

        function dragEnd() {
            if (!isDragging) return;
            isDragging = false;
            document.removeEventListener('mousemove', dragging);
            document.removeEventListener('touchmove', dragging);
            
            // 위치 저장
            localStorage.setItem('fab-right', fab.style.right);
            localStorage.setItem('fab-bottom', fab.style.bottom);
        }
    })();

    document.addEventListener('DOMContentLoaded', initSongs);
    document.addEventListener('DOMContentLoaded', function() {
        var ap = document.getElementById('audio-player');
        if (ap) ap.volume = 0.6;
    });
    window.addEventListener('songsLoaded', initSongs);

    // [Tempo Control]
    let currentPitch = 0;
    
    function setTempo(val) {
        const audio = document.getElementById('audio-player');
        if(audio) {
            const rate = parseFloat(val);
            audio.playbackRate = rate;
            
            const disp = document.getElementById('tempo-display');
            if(disp) disp.innerText = rate.toFixed(2) + "x";
            
            // Vinyl 모드 Pitch 표시 업데이트 (서버 Pitch와 별개)
            updatePitchDisplay(rate);
        }
    }
    
    // [New] 서버 키 조절 (FFmpeg) - 안전한 재생 로직 적용
    function changePitch(delta) {
        currentPitch += delta;
        const disp = document.getElementById('server-pitch-display');
        if(disp) {
             const sign = currentPitch > 0 ? "+" : "";
             disp.innerText = sign + currentPitch;
             disp.style.color = currentPitch !== 0 ? "#ffeb3b" : "#00d2ff";
        }
        
        const audio = document.getElementById('audio-player');
        if(audio) {
            const curTime = audio.currentTime;
            const isPaused = audio.paused;
            // 현재 곡 경로가 있어야 함
            if(currentPath) {
                 const safePath = encodeURIComponent(decodeURIComponent(currentPath));
                 // [V70.0 Fix] 타임스탬프 추가로 캐시 무력화 & 명시적 load() 호출
                 const streamUrl = `/stream_pitch?path=${safePath}&pitch=${currentPitch}&_t=${Date.now()}`;
                 
                 audio.pause();
                 audio.crossOrigin = "anonymous"; // [V99.97] Force CORS attribute
                 audio.src = streamUrl;
                 audio.load(); // 중요: 이전 미디어 상태 초기화
                 
                 audio.onloadeddata = () => {
                    audio.currentTime = curTime;
                    if(!isPaused) {
                        const playPromise = audio.play();
                        if (playPromise !== undefined) {
                            playPromise.catch(error => { console.log("Play interrupted:", error); });
                        }
                        scheduleLeveling(currentPath || undefined);
                    }
                };
            }
        }
    }

    function toggleVinyl(checked) {
        const audio = document.getElementById('audio-player');
        if(audio) {
            const p = !checked;
            if(audio.mozPreservesPitch !== undefined) audio.mozPreservesPitch = p;
            else if(audio.webkitPreservesPitch !== undefined) audio.webkitPreservesPitch = p;
            else audio.preservesPitch = p;
            
            updatePitchDisplay(audio.playbackRate);
        }
    }
    
    function updatePitchDisplay(rate) {
        const pDisp = document.getElementById('pitch-display');
        const vChk = document.getElementById('vinyl-mode');
        
        if(vChk && vChk.checked) {
            const semitones = 12 * Math.log2(rate);
            const sign = semitones > 0 ? "+" : "";
            pDisp.innerText = `(${sign}${semitones.toFixed(1)})`;
            pDisp.style.visibility = 'visible';
            pDisp.style.color = Math.abs(semitones) > 0.1 ? '#00d2ff' : '#aaa';
        } else {
            pDisp.style.visibility = 'hidden';
        }
    }