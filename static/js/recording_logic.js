// Jukebox Recording Engine v1.2 (Integrated Streaming Support)
// This file contains all logic for audio recording, processing, and UI management.

(function() {
    'use strict';

    // --- Global State & Configuration ---
    let state = {
        isRecording: false,
        isAudioLoaded: false,
        currentAudioSource: null, // 'server' or 'local'
        currentAudioFile: null, // Blob for local file
        currentSongInfo: { artist: null, title: null, path: null },
        recorder: null,
        audioContext: null,
        audioChunks: [],
        recordedBlob: null,
        recordedPlayer: null, // [V102.0] Player for recorded blob
        hasSaved: false, // [V102.1] 저장 완료 여부 플래그
        micStream: null,
        systemStream: null, // [V1.2] 스트리밍 모드 시스템 오디오 캡처용 스트림
        sourceNode: null,
        systemSourceNode: null, // [V1.2] 시스템 오디오 소스 노드
        gainNode: null,
        micGainNode: null,
        masterGainNode: null, // [V98.8] Master Volume Gain
        destNode: null,
        micAnalyser: null,
        mrAnalyser: null,
        streamingWaiting: false,    // [V1.3] 스트리밍 소리 감지 대기 중 여부
        streamingWatchId: null,     // [V1.3] 감지 루프 requestAnimationFrame ID
        floatTimerInterval: null,   // [V1.3] 플로팅 팝업 현재 곡 타이머
        floatRecordStart: null,     // [V1.3] 현재 곡 녹음 시작 시각
        floatTotalSeconds: 0,       // [V1.3] 누적 녹음 시간(초)
        floatTrackCount: 0,         // [V1.3] 녹음된 곡 수
        isStreamingSession: false,  // [V1.3] 스트리밍 세션 진행 중 여부
        pipVideo: null,             // [V1.4] PiP 비디오 엘리먼트
        pipCanvas: null,            // [V1.4] PiP 캔버스
        pipCtx: null,               // [V1.4] PiP 캔버스 컨텍스트
        pipAnimId: null,            // [V1.4] PiP 렌더 루프 ID
        pipStatus: 'waiting',       // [V1.4] PiP 표시 상태
        docPipWindow: null,         // [V1.5] Document PiP 창 (실제 클릭 가능 버튼용)
        docPipUpdateInterval: null, // [V1.5] Document PiP 상태 갱신 타이머
        _onRecorderStoppedResolve: null, // 스트리밍 완료 시 recorder.onstop 대기용
        recordedBlobs: [],                // 스트리밍 여러 곡 (들어보기 전체 재생용)
        recordedPlayIndex: 0,              // 들어보기 재생 중 현재 곡 인덱스
        _serverPreviewTriedForPlayback: false, // 들어보기 실패 시 서버 MP3 변환 1회만 시도
        mixGain: null,              // [V104] 스트리밍 시 마이크+시스템 믹스 (PCM 캡처용)
        recordingScriptProcessor: null,
        pcmChunks: [],              // 스트리밍 PCM → WAV 변환용
        streamingWavBlob: null,      // 스트리밍 트랙별 WAV (온전한 파일 보장)
        stereoChannelMerger: null,  // [채점용] L=마이크, R=음원 스테레오 분리 시 ChannelMergerNode
        pcmChunksStereo: null,       // 스트리밍 스테레오 WAV용 [leftChunks, rightChunks]
        normalizationGain: 1         // [볼륨 레벨링] 반주 버퍼 피크 정규화 gain (노멀 수준)
    };

    let animationId = null;
    let lastLyricIdx = -1; // [Moved] Lyrics sync state

    // --- DOM Element Cache ---
    const elements = {};

    function cacheDOMElements() {
        // --- Buttons ---
        elements.localFileBtn = document.getElementById('local-file-input-btn');
        elements.localFileInput = document.getElementById('local-file-input');
        elements.recordBtn = document.getElementById('record-btn');
        
        // --- Modals ---
        elements.recordModal = document.getElementById('record-options-modal');
        elements.resultModal = document.getElementById('record-result-modal');
        
        // --- Record Modal Elements (New Full Screen IDs) ---
        elements.closeRecordModalBtn = document.getElementById('close-record-modal');
        elements.lyricsMountPoint = document.getElementById('record-lyrics-mount-point');
        elements.localFileChangeBtn = document.getElementById('local-file-change-btn');

        elements.recordModeSolo = document.getElementById('record-mode-solo');
        elements.recordModeDuet = document.getElementById('record-mode-duet');
        elements.recordModeStreaming = document.getElementById('record-mode-streaming'); // [V1.2]
        elements.headphoneWarning = document.getElementById('headphone-warning');
        
        elements.volumeBalanceSlider = document.getElementById('volume-balance');
        elements.stereoSplitForGradingCheckbox = document.getElementById('stereo-split-for-grading');
        elements.startRecordingBtn = document.getElementById('start-recording-btn');
        elements.postRecordActions = document.getElementById('post-record-actions'); // [V102.0]
        elements.studioPlayRecordedBtn = document.getElementById('studio-play-recorded-btn'); // [V102.0]
        elements.studioSaveBtn = document.getElementById('studio-save-btn'); // [V102.0]
        elements.studioDiscardBtn = document.getElementById('studio-discard-btn'); // [V105.0]
        elements.studioPlaybackControls = document.getElementById('studio-playback-controls');
        elements.studioSeekBar = document.getElementById('studio-seek-bar');
        elements.studioTimeText = document.getElementById('studio-time-text');
        elements.studioTrackInfo = document.getElementById('studio-track-info');
        elements.studioPrevTrack = document.getElementById('studio-prev-track');
        elements.studioNextTrack = document.getElementById('studio-next-track');
        elements.previewBtn = document.getElementById('preview-btn');

        // --- Result Modal Elements ---
        elements.resultAudioPlayer = document.getElementById('result-audio-player');
        elements.saveToDeviceBtn = document.getElementById('save-to-device-btn');
        elements.checkScoreBtn = document.getElementById('check-score-btn');
        elements.closeResultBtn = document.getElementById('close-result-btn');
        elements.scoreResultText = document.getElementById('score-result-text');

        // [V98.4] Level Meters
        elements.meterMic = document.getElementById('meter-mic');
        elements.meterMr = document.getElementById('meter-mr');
        
        // [V98.7] Visualizer & Monitoring & Volume
        elements.visualizerCanvas = document.getElementById('audio-visualizer');
        elements.monitoringBtn = document.getElementById('monitoring-toggle-btn');
        elements.masterVolumeSlider = document.getElementById('rec-master-volume');
        elements.recTimeDisplay = document.getElementById('rec-time-display'); // [V99.1] Time Display

        // --- Other UI ---
        elements.audioPlayer = document.getElementById('audio-player');

        // [V1.3] 스트리밍 플로팅 팝업
        elements.floatPopup      = document.getElementById('streaming-float-popup');
        elements.floatBtn        = document.getElementById('streaming-float-btn');
        elements.floatDone       = document.getElementById('streaming-float-done');
        elements.floatPipBtn      = document.getElementById('streaming-float-pip-btn');
        elements.floatStatus     = document.getElementById('streaming-float-status');
        elements.floatTime       = document.getElementById('streaming-float-time');
        elements.floatTotal      = document.getElementById('streaming-float-total');
        elements.floatCount      = document.getElementById('streaming-float-count');
        elements.floatHandle     = document.getElementById('streaming-float-handle');
        elements.floatOverlay    = null; // ensureFloatOverlay()에서 생성
    }

    // --- Initialization ---
    function initialize() {
        cacheDOMElements();
        addEventListeners();
        console.log("Recording Engine Initialized (v1.2 Streaming Integration).");
    }
    
    // [V99.1] Resize Canvas when visible
    function resizeCanvas() {
        if (elements.visualizerCanvas) {
            elements.visualizerCanvas.width = elements.visualizerCanvas.offsetWidth;
            elements.visualizerCanvas.height = elements.visualizerCanvas.offsetHeight;
        }
    }

    // --- Event Listeners ---
    function addEventListeners() {
        // Main Screen
        if(elements.localFileBtn) elements.localFileBtn.addEventListener('click', () => elements.localFileInput.click()); 
        if(elements.localFileInput) elements.localFileInput.addEventListener('change', handleLocalFileSelect);
        if(elements.recordBtn) elements.recordBtn.addEventListener('click', openRecordModal);

        // Record Modal (Full Screen)
        if(elements.localFileChangeBtn) elements.localFileChangeBtn.addEventListener('click', () => elements.localFileInput.click());
        
        // [V1.2] 모드 탭 시각적 활성화 헬퍼
        function activateModeTab(mode) {
            const tabs = {
                solo:      document.getElementById('label-mode-solo'),
                duet:      document.getElementById('label-mode-duet'),
                streaming: document.getElementById('label-mode-streaming')
            };
            const activeStyle  = { background: '#005a9e', color: '#fff' };
            const defaultStyle = { background: 'transparent', color: '#aaa' };
            Object.keys(tabs).forEach(key => {
                if (!tabs[key]) return;
                const s = key === mode ? activeStyle : defaultStyle;
                tabs[key].style.background = s.background;
                tabs[key].style.color = s.color;
            });
        }

        if(elements.recordModeSolo) {
            elements.recordModeSolo.addEventListener('change', () => {
                activateModeTab('solo');
                if(elements.headphoneWarning) elements.headphoneWarning.style.display = 'none';
                const sWarn = document.getElementById('streaming-warning');
                if(sWarn) sWarn.style.display = 'none';
                // 미리듣기 버튼 복원
                if(elements.previewBtn) elements.previewBtn.style.opacity = '1';
                if(elements.previewBtn) elements.previewBtn.disabled = false;
            });
        }
        if(elements.recordModeDuet) {
            elements.recordModeDuet.addEventListener('change', () => {
                activateModeTab('duet');
                if(elements.headphoneWarning) elements.headphoneWarning.style.display = 'block';
                const sWarn = document.getElementById('streaming-warning');
                if(sWarn) sWarn.style.display = 'none';
                // 미리듣기 버튼 복원
                if(elements.previewBtn) elements.previewBtn.style.opacity = '1';
                if(elements.previewBtn) elements.previewBtn.disabled = false;
            });
        }
        // [V1.2] 스트리밍 모드 이벤트 리스너
        if(elements.recordModeStreaming) {
            elements.recordModeStreaming.addEventListener('change', () => {
                activateModeTab('streaming');
                const sWarn = document.getElementById('streaming-warning');
                if(sWarn) sWarn.style.display = 'block';
                if(elements.headphoneWarning) elements.headphoneWarning.style.display = 'block';
                // 스트리밍 모드에서는 내부 반주 미리듣기 불필요 → 비활성화
                if(elements.previewBtn) {
                    elements.previewBtn.style.opacity = '0.35';
                    elements.previewBtn.disabled = true;
                }
            });
        }
        
        if(elements.startRecordingBtn) elements.startRecordingBtn.addEventListener('click', toggleRecording);
        if(elements.studioPlayRecordedBtn) elements.studioPlayRecordedBtn.addEventListener('click', playRecordedInStudio);
        initStudioPlaybackControls();
        if(elements.studioSaveBtn) elements.studioSaveBtn.addEventListener('click', () => elements.resultModal.style.display = 'flex'); // [V102.0]
        if(elements.studioDiscardBtn) elements.studioDiscardBtn.addEventListener('click', discardRecording); // [V105.0]
        
        if(elements.closeRecordModalBtn) {
            elements.closeRecordModalBtn.addEventListener('click', closeRecordModal);
        }
        
        if(elements.previewBtn) elements.previewBtn.addEventListener('click', togglePreview);

        // [V98.7] Monitoring Toggle
        if(elements.monitoringBtn) elements.monitoringBtn.addEventListener('click', toggleMonitoring);
        
        // [V99.0] Master Volume Control
        if(elements.masterVolumeSlider) {
             elements.masterVolumeSlider.addEventListener('input', (e) => {
                 const vol = parseFloat(e.target.value);
                 if(state.masterGainNode) state.masterGainNode.gain.value = vol;
                 if(elements.audioPlayer) elements.audioPlayer.volume = vol;
             });
        }
        
        // Result Modal
        if(elements.saveToDeviceBtn) elements.saveToDeviceBtn.addEventListener('click', () => saveRecordingToDevice('webm'));
        if(elements.checkScoreBtn) elements.checkScoreBtn.addEventListener('click', checkScore);
        if(elements.closeResultBtn) elements.closeResultBtn.addEventListener('click', closeResultModal);
        
        // Volume Slider
        if (elements.volumeBalanceSlider) {
            elements.volumeBalanceSlider.addEventListener('input', setVolumeBalance);
        }

        // [V1.3] 플로팅 팝업 이벤트 (클릭이 모달에 가려지지 않도록 stopPropagation)
        if (elements.floatBtn) {
            elements.floatBtn.addEventListener('click', (e) => { e.stopPropagation(); toggleFloatRecording(); });
            elements.floatBtn.addEventListener('touchend', (e) => { e.preventDefault(); e.stopPropagation(); toggleFloatRecording(); }, { passive: false });
        }
        if (elements.floatDone) {
            elements.floatDone.addEventListener('click', (e) => { e.stopPropagation(); if (state.floatTrackCount > 0) finishStreamingSession(); });
            elements.floatDone.addEventListener('touchend', (e) => { e.stopPropagation(); if (state.floatTrackCount > 0) { e.preventDefault(); finishStreamingSession(); } }, { passive: false });
        }
        if (elements.floatPipBtn) {
            elements.floatPipBtn.addEventListener('click', (e) => { e.stopPropagation(); openPiPFromButton(); });
            elements.floatPipBtn.addEventListener('touchend', (e) => { e.preventDefault(); e.stopPropagation(); openPiPFromButton(); }, { passive: false });
        }
        if (elements.floatHandle) {
            initFloatDrag();
        }
        ensureFloatOverlay();
    }

    // --- Lyrics Moving Logic ---
    function moveLyricsToModal() {
        const lyricsArea = document.getElementById('lyrics-scroll-area');
        if (lyricsArea && elements.lyricsMountPoint) {
            elements.lyricsMountPoint.appendChild(lyricsArea);
        }
    }

    function restoreLyricsFromModal() {
        const lyricsArea = document.getElementById('lyrics-scroll-area');
        const originalContainer = document.querySelector('.lyrics-box');
        const fabGroup = document.getElementById('fab-group');
        
        if (lyricsArea && originalContainer) {
            if (fabGroup && fabGroup.parentNode === originalContainer) {
                originalContainer.insertBefore(lyricsArea, fabGroup);
            } else {
                originalContainer.appendChild(lyricsArea);
            }
        }
    }

    // --- Core Logic ---

    async function handleLocalFileSelect(event) {
        const file = event.target.files[0];
        if (!file || !file.type.startsWith('audio/')) {
            alert('Please select a valid audio file.');
            return;
        }

        console.log("Local file selected:", file.name);
        state.currentAudioFile = file;
        state.currentAudioSource = 'local';
        
        const nameDisplay = document.getElementById('selected-file-name');
        if(nameDisplay) nameDisplay.innerText = "Loaded: " + file.name;

        const fileURL = URL.createObjectURL(file);
        elements.audioPlayer.src = fileURL;
        state.isAudioLoaded = true;
        
        const trackTitle = document.getElementById('track-title');
        if(trackTitle) trackTitle.innerText = `LOCAL: ${file.name}`;
        
        elements.audioPlayer.pause();
        elements.audioPlayer.currentTime = 0;

        extractMetadataAndFetchLyrics(file);
    }

    function extractMetadataAndFetchLyrics(file) {
        window.jsmediatags.read(file, {
            onSuccess: function(tag) {
                const tags = tag.tags;
                const artist = tags.artist || 'Unknown';
                const title = tags.title || 'Unknown';
                console.log(`Metadata found: ${artist} - ${title}`);
                fetchLyricsForLocalFile(artist, title);
            },
            onError: function(error) {
                console.error('Error reading metadata:', error);
                showLocalLyricsResult(null); 
            }
        });
    }
    
    async function fetchLyricsForLocalFile(artist, title) {
        console.log(`Fetching lyrics from server for: ${artist} - ${title}`);
        setTimeout(() => {
            console.log("Server lyric search placeholder complete.");
            const lyricsFound = false;
            showLocalLyricsResult(lyricsFound ? "Lyrics found..." : null);
        }, 2000);
    }

    function showLocalLyricsResult(lyricsContent) {
        const lyricsContainer = document.getElementById('lyrics-content');
        if (lyricsContent) {
            // Render lyrics (logic to be implemented)
        } else {
            lyricsContainer.innerHTML = `
                <div class="lyric-line status-msg">
                    ❌ 가사를 찾을 수 없습니다.
                    <br><br>
                    <button id="ai-for-local-btn" class="tiny-btn" style="background:#005a9e;">🎧 AI로 가사 듣기</button>
                </div>
            `;
            document.getElementById('ai-for-local-btn').addEventListener('click', handleAiForLocalFile);
        }
    }

    function handleAiForLocalFile() {
        if (!state.currentAudioFile) return;
        const consent = confirm(
            "AI 가사 분석을 위해 오디오 파일을 서버로 임시 전송합니다.\n\n" +
            "- 전송된 파일은 가사 분석 용도로만 사용됩니다.\n" +
            "- 서버는 파일을 저장하지 않으며, 분석 후 즉시 영구적으로 삭제됩니다.\n\n" +
            "계속 진행하시겠습니까?"
        );
        if (consent) {
            console.log("User consented. Uploading file to AI for transcription...");
            alert("AI 분석 기능은 현재 개발 중입니다.");
        }
    }

    // [볼륨 레벨링] 버퍼 피크 측정 후 타깃(노멀 ≈ -6 dBFS)에 맞게 gain. 조용한 곡은 올리고, 시끄러운 곡은 내림.
    function computeNormalizationGain(audioBuffer) {
        if (!audioBuffer || audioBuffer.length === 0) return 1;
        let peak = 0;
        const numCh = audioBuffer.numberOfChannels;
        for (let ch = 0; ch < numCh; ch++) {
            const data = audioBuffer.getChannelData(ch);
            for (let i = 0; i < data.length; i++) {
                const v = Math.abs(data[i]);
                if (v > peak) peak = v;
            }
        }
        if (peak < 1e-6) return 1;
        const targetPeakLinear = Math.pow(10, -6 / 20); // 노멀 수준 (-6 dBFS)
        const gain = Math.min(4, targetPeakLinear / peak);
        return gain;
    }

    // [V100.0] New Audio Engine: Buffer Loader
    async function loadAudioBuffer(url) {
        try {
            const targetInfo = document.getElementById('target-song-info');
            const originalText = targetInfo ? targetInfo.innerText : "";
            if(targetInfo) targetInfo.innerText = "🎹 반주(MR) 로딩 중... (잠시만요)";
            
            const response = await fetch(url);
            const arrayBuffer = await response.arrayBuffer();
            
            if (!state.audioContext) state.audioContext = new (window.AudioContext || window.webkitAudioContext)();
            const audioBuffer = await state.audioContext.decodeAudioData(arrayBuffer);
            state.audioBuffer = audioBuffer;
            state.normalizationGain = computeNormalizationGain(audioBuffer);
            state.isAudioLoaded = true;
            
            console.log("Audio Buffer Loaded:", audioBuffer.duration, "seconds, normalizationGain:", state.normalizationGain.toFixed(3));
            if(targetInfo) targetInfo.innerText = originalText;
            return true;
        } catch (e) {
            console.error("Buffer Load Failed:", e);
            alert("MR 로딩 실패: " + e.message);
            return false;
        }
    }

    // [V100.0] Modified Open Record Modal
    function openRecordModal() {
        moveLyricsToModal();
        lastLyricIdx = -1;
        
        if(elements.audioPlayer) {
            elements.audioPlayer.pause();
            elements.audioPlayer.currentTime = 0;
        }
        if(elements.previewBtn) elements.previewBtn.innerText = "▶ 미리듣기";

        const targetInfo = document.getElementById('target-song-info');
        if (targetInfo) {
            if (state.currentAudioSource === 'local' && state.currentAudioFile) {
                targetInfo.innerText = "📄 " + state.currentAudioFile.name;
            } else {
                const titleEl = document.getElementById('track-title');
                targetInfo.innerText = titleEl ? titleEl.innerText : "Server Track";
            }
        }

        setVolumeBalance();
        elements.recordModal.style.display = 'flex';
        resetStudioState();

        resizeCanvas();
        updateTimeDisplay(0);
        
        const currentSrc = elements.audioPlayer.src;
        if (currentSrc) {
            loadAudioBuffer(currentSrc);
        } else if(state.currentAudioFile) {
            const reader = new FileReader();
            reader.onload = async (e) => {
                const ctx = new (window.AudioContext || window.webkitAudioContext)();
                state.audioContext = ctx;
                state.audioBuffer = await ctx.decodeAudioData(e.target.result);
                state.normalizationGain = computeNormalizationGain(state.audioBuffer);
                state.isAudioLoaded = true;
            };
            reader.readAsArrayBuffer(state.currentAudioFile);
        }
    }

    function closeRecordModal() {
        console.log("Closing Record Modal...");
        
        if (state.isRecording) stopRecording();
        
        if (state.playSource) {
            try { state.playSource.stop(); } catch(e){}
            state.playSource = null;
        }

        if (state.recordedPlayer) {
            state.recordedPlayer.pause();
            state.recordedPlayer = null;
        }
        
        cleanUpAudio();
        
        if (elements.recordModal) elements.recordModal.style.display = 'none';
        restoreLyricsFromModal();
        
        console.log("Record Modal Closed & Cleaned up.");
    }
    
    // [V100.0] Buffer Playback Logic
    function playBuffer(startAt = 0) {
        if (!state.audioBuffer || !state.audioContext) return;
        
        if (state.playSource) {
            try { state.playSource.stop(); } catch(e){}
            state.playSource = null;
        }
        
        const source = state.audioContext.createBufferSource();
        source.buffer = state.audioBuffer;
        state.playSource = source;
        state.startTime = state.audioContext.currentTime - startAt;
        
        if (!state.masterGainNode) {
            state.masterGainNode = state.audioContext.createGain();
            state.masterGainNode.connect(state.audioContext.destination);
        }
        
        if (!state.gainNode) state.gainNode = state.audioContext.createGain();
        if (!state.mrAnalyser) {
            state.mrAnalyser = state.audioContext.createAnalyser();
            state.mrAnalyser.fftSize = 1024;
        }
        
        source.connect(state.gainNode);
        state.gainNode.connect(state.masterGainNode);
        state.gainNode.connect(state.mrAnalyser);
        
        if (state.isRecording && state.destNode) {
            if (state.stereoChannelMerger) state.gainNode.connect(state.stereoChannelMerger, 0, 1);
            else state.gainNode.connect(state.destNode);
        }
        
        source.start(0, startAt);
        source.onended = () => {
            if (!state.isRecording) {
                elements.previewBtn.innerText = "▶ 미리듣기";
                if(animationId) cancelAnimationFrame(animationId);
            }
        };
    }

    // [V100.0] Toggle Preview with Buffer
    async function togglePreview() {
        const btnText = elements.previewBtn.innerText;
        
        if (btnText.includes("중지") || btnText.includes("Stop")) {
            cleanUpAudio();
            elements.previewBtn.innerText = "▶ 미리듣기";
            if (elements.meterMic) elements.meterMic.style.height = '0%';
            if (elements.meterMr) elements.meterMr.style.height = '0%';
        } else {
            console.log("[REC] Starting preview (mic monitoring)...");
            if (!state.audioBuffer) {
                const currentSrc = elements.audioPlayer.src;
                if(currentSrc) await loadAudioBuffer(currentSrc);
                else return;
            }
            await setupAudioContext(false);
            if(!animationId) startMeterAnimation();
            playBuffer(0); 
            elements.previewBtn.innerText = "⏸ 중지";
        }
    }

    function toggleMonitoring() {
        if (!state.masterGainNode) return;
        const isMuted = state.masterGainNode.gain.value === 0;
        if (isMuted) {
            const vol = elements.masterVolumeSlider ? parseFloat(elements.masterVolumeSlider.value) : 1.0;
            state.masterGainNode.gain.value = vol;
            if(elements.monitoringBtn) elements.monitoringBtn.innerText = "🔊 모니터링 켜짐";
            console.log("[REC] Monitoring Unmuted");
        } else {
            state.masterGainNode.gain.value = 0;
            if(elements.monitoringBtn) elements.monitoringBtn.innerText = "🔇 모니터링 끔";
            console.log("[REC] Monitoring Muted (Recording continues)");
        }
    }

    function toggleRecording() {
        // [V1.3] 소리 감지 대기 중일 때 버튼 누르면 대기 취소
        if (state.streamingWaiting) {
            state.streamingWaiting = false;
            if (state.streamingWatchId) {
                cancelAnimationFrame(state.streamingWatchId);
                state.streamingWatchId = null;
            }
            clearInterval(state._pulseTimer);
            state.isRecording = false;
            cleanUpAudio();
            updateRecordButtonUI('idle');
            updateFloatPopup('waiting'); // 팝업은 대기 상태 유지
            console.log("[REC] Streaming wait cancelled by user.");
            return;
        }
        if (state.isRecording) stopRecording();
        else startRecording();
    }
    
    // [V103.0] Stop Recording
    async function stopRecording() {
        if (!state.isRecording) return;
        
        // [V1.3] 소리 감지 대기 중이었다면 취소
        if (state.streamingWaiting) {
            state.streamingWaiting = false;
            if (state.streamingWatchId) {
                cancelAnimationFrame(state.streamingWatchId);
                state.streamingWatchId = null;
            }
            clearInterval(state._pulseTimer);
        }
        
        console.log("[REC] Stopping recording and releasing resources...");

        if (state.playSource) {
            try { state.playSource.stop(); } catch(e){}
            state.playSource = null;
        }

        let stoppedPromise = null;
        if (state.recorder && state.recorder.state !== 'inactive') {
            if (state.isStreamingSession) {
                stoppedPromise = new Promise(resolve => { state._onRecorderStoppedResolve = resolve; });
            }
            try {
                if (state.recorder.state === 'recording' && state.recorder.requestData) state.recorder.requestData();
            } catch (e) {}
            // [V104] 스트리밍: PCM → WAV로 온전한 파일 생성 후 사용
            if (state.isStreamingSession && state.recordingScriptProcessor) {
                try {
                    state.recordingScriptProcessor.disconnect();
                    state.recordingScriptProcessor.onaudioprocess = null;
                } catch (err) {}
                state.recordingScriptProcessor = null;
                const sr = state.audioContext ? state.audioContext.sampleRate : 44100;
                if (state.pcmChunksStereo && state.pcmChunksStereo[0].length > 0) {
                    state.streamingWavBlob = buildWavBlobFromPcmStereo(state.pcmChunksStereo[0], state.pcmChunksStereo[1], sr);
                    state.pcmChunksStereo = null;
                } else if (state.pcmChunks.length > 0) {
                    state.streamingWavBlob = buildWavBlobFromPcm(state.pcmChunks, sr);
                }
                state.pcmChunks = [];
            }
            await new Promise(function(r) { setTimeout(r, 350); });
            state.recorder.stop();
        }
        
        if (state.isStreamingSession) {
            // 연속 녹음: 다음 곡 대기를 위해 오디오 그래프(destNode, mic, systemStream) 유지
            state.isRecording = false;
            updateRecordButtonUI('idle');
            updateFloatPopup('stopped');
            if (stoppedPromise) return stoppedPromise;
            return;
        } else {
            // 솔로/듀엣 등: 전부 해제
            if (state.systemStream) {
                state.systemStream.getTracks().forEach(t => t.stop());
                state.systemStream = null;
            }
            cleanUpAudio();
            state.isRecording = false;
            updateRecordButtonUI('idle');
        }
    }

    // [V104] PCM 청크 배열 → WAV Blob (항상 온전한 파일, 스트리밍용)
    function buildWavBlobFromPcm(pcmChunks, sampleRate) {
        if (!pcmChunks || pcmChunks.length === 0) return null;
        let totalLen = 0;
        for (let i = 0; i < pcmChunks.length; i++) totalLen += pcmChunks[i].length;
        const numSamples = totalLen;
        const buffer = new ArrayBuffer(44 + numSamples * 2);
        const view = new DataView(buffer);
        const writeStr = (offset, str) => { for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i)); };
        writeStr(0, 'RIFF');
        view.setUint32(4, 36 + numSamples * 2, true);
        writeStr(8, 'WAVE');
        writeStr(12, 'fmt ');
        view.setUint32(16, 16, true);
        view.setUint16(20, 1, true);
        view.setUint16(22, 1, true);
        view.setUint32(24, sampleRate, true);
        view.setUint32(28, sampleRate * 2, true);
        view.setUint16(32, 2, true);
        view.setUint16(34, 16, true);
        writeStr(36, 'data');
        view.setUint32(40, numSamples * 2, true);
        const int16 = new Int16Array(buffer, 44, numSamples);
        let offset = 0;
        for (let c = 0; c < pcmChunks.length; c++) {
            const f = pcmChunks[c];
            for (let i = 0; i < f.length; i++, offset++) int16[offset] = Math.max(-32768, Math.min(32767, Math.floor(f[i] * 32768)));
        }
        return new Blob([buffer], { type: 'audio/wav' });
    }

    // [채점용] 스테레오 PCM (L=마이크, R=음원) → WAV Blob
    function buildWavBlobFromPcmStereo(leftChunks, rightChunks, sampleRate) {
        if (!leftChunks || !rightChunks || leftChunks.length === 0 || rightChunks.length === 0) return null;
        let totalLen = 0;
        for (let i = 0; i < leftChunks.length; i++) totalLen += leftChunks[i].length;
        const numSamples = totalLen * 2;
        const buffer = new ArrayBuffer(44 + numSamples * 2);
        const view = new DataView(buffer);
        const writeStr = (offset, str) => { for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i)); };
        writeStr(0, 'RIFF');
        view.setUint32(4, 36 + numSamples * 2, true);
        writeStr(8, 'WAVE');
        writeStr(12, 'fmt ');
        view.setUint32(16, 16, true);
        view.setUint16(20, 1, true);
        view.setUint16(22, 2, true);
        view.setUint32(24, sampleRate, true);
        view.setUint32(28, sampleRate * 4, true);
        view.setUint16(32, 4, true);
        view.setUint16(34, 16, true);
        writeStr(36, 'data');
        view.setUint32(40, numSamples * 2, true);
        const int16 = new Int16Array(buffer, 44, numSamples);
        let offset = 0;
        for (let c = 0; c < leftChunks.length; c++) {
            const left = leftChunks[c];
            const right = rightChunks[c];
            for (let i = 0; i < left.length; i++) {
                int16[offset++] = Math.max(-32768, Math.min(32767, Math.floor(left[i] * 32768)));
                int16[offset++] = Math.max(-32768, Math.min(32767, Math.floor(right[i] * 32768)));
            }
        }
        return new Blob([buffer], { type: 'audio/wav' });
    }

    // [V98.3] Helper: WebM 우선(서버 MP3 변환 안정), MP4는 브라우저마다 조각형이라 FFmpeg에서 깨질 수 있음
    function getSupportedMimeType() {
        const types = [
            'audio/webm',
            'audio/webm;codecs=opus',
            'audio/mp4',
            'audio/mp4;codecs=mp4a',
            'audio/ogg;codecs=opus',
            'audio/ogg',
            'audio/mpeg'
        ];
        for (const type of types) {
            if (MediaRecorder.isTypeSupported(type)) return type;
        }
        return '';
    }

    // [V1.2] Setup Audio Context & Streams (Streaming Mode Integrated)
    async function setupAudioContext(isRecording) {
        if (!state.audioContext) {
            state.audioContext = new (window.AudioContext || window.webkitAudioContext)();
        }
        if (state.audioContext.state === 'suspended') {
            await state.audioContext.resume();
        }

        // 1. Mic Stream Setup
        if (!state.micStream) {
            try {
                state.micStream = await navigator.mediaDevices.getUserMedia({
                    audio: {
                        echoCancellation: true,
                        noiseSuppression: true,
                        autoGainControl: false
                    }
                });
            } catch (err) {
                console.warn("Mic Access Failed:", err);
                if (isRecording) {
                    if (!window.isSecureContext) {
                        const modal = document.getElementById('mic-permission-help-modal');
                        if (modal) {
                            modal.style.display = 'flex';
                            const originInput = document.getElementById('current-origin-url');
                            if(originInput) originInput.value = window.location.origin;
                        } else {
                            alert("마이크 권한 오류: 보안되지 않은 연결(HTTP)에서는 마이크를 사용할 수 없습니다.\n(chrome://flags 설정 필요)");
                        }
                    } else {
                        alert("마이크 권한이 거부되었거나 장치를 찾을 수 없습니다.\n브라우저 설정에서 마이크 권한을 허용해주세요.");
                    }
                    return false;
                }
            }
        }

        // [V1.2] 2. System Audio Stream Setup (스트리밍 모드 전용)
        const isStreamingMode = isRecording && elements.recordModeStreaming && elements.recordModeStreaming.checked;
        if (isStreamingMode && !state.systemStream) {
            try {
                state.systemStream = await navigator.mediaDevices.getDisplayMedia({
                    video: true,
                    audio: true
                });
                
                const audioTracks = state.systemStream.getAudioTracks();
                if (audioTracks.length === 0) {
                    alert("시스템 오디오가 공유되지 않았습니다.\n공유 창 하단의 '시스템 오디오 공유' 체크박스를 확인해 주세요.");
                    state.systemStream.getTracks().forEach(t => t.stop());
                    state.systemStream = null;
                    return false;
                }
                console.log("[REC] System audio stream acquired.");
            } catch (err) {
                console.error("System Audio Capture Error:", err);
                alert("시스템 오디오 캡처에 실패했습니다: " + err.message);
                return false;
            }
        }

        // 3. Master Gain Node
        if (!state.masterGainNode) {
            state.masterGainNode = state.audioContext.createGain();
            state.masterGainNode.connect(state.audioContext.destination);
        }

        // 4. Mic Node Connection
        if (state.micStream) {
            if (!state.micGainNode) state.micGainNode = state.audioContext.createGain();
            if (!state.sourceNode) state.sourceNode = state.audioContext.createMediaStreamSource(state.micStream);
            if (!state.micAnalyser) {
                state.micAnalyser = state.audioContext.createAnalyser();
                state.micAnalyser.fftSize = 1024;
            }
            state.sourceNode.connect(state.micGainNode);
            state.micGainNode.connect(state.masterGainNode); // 모니터링
            state.micGainNode.connect(state.micAnalyser);
        }

        // [V1.2] 5. System Audio Node Connection
        if (state.systemStream) {
            if (!state.systemSourceNode) {
                state.systemSourceNode = state.audioContext.createMediaStreamSource(state.systemStream);
            }
            if (!state.gainNode) state.gainNode = state.audioContext.createGain();
            if (!state.mrAnalyser) {
                state.mrAnalyser = state.audioContext.createAnalyser();
                state.mrAnalyser.fftSize = 1024;
            }
            state.systemSourceNode.connect(state.gainNode);
            state.gainNode.connect(state.mrAnalyser);     // 시각화(파형 표시)
            state.gainNode.connect(state.masterGainNode); // 모니터링(스피커 출력)
            // [V1.2 BugFix] destNode 연결은 아래 isRecording 블록에서 처리
        }

        // MR Analyser (버퍼 재생 모드용 — 시스템 스트림 없을 때 생성)
        if (!state.mrAnalyser) {
            state.mrAnalyser = state.audioContext.createAnalyser();
            state.mrAnalyser.fftSize = 1024;
        }

        // 6. Recording Destination Node 생성 및 연결
        if (isRecording) {
            if (!state.destNode) {
                state.destNode = state.audioContext.createMediaStreamDestination();
                console.log("[REC] Audio destination node created.");
            }
            const isStreamingModeSetup = elements.recordModeStreaming && elements.recordModeStreaming.checked;
            const stereoSplit = elements.stereoSplitForGradingCheckbox && elements.stereoSplitForGradingCheckbox.checked;

            // [채점용] 스테레오 분리: L=마이크, R=음원 (솔로는 R=무음)
            if (stereoSplit) {
                if (!state.stereoChannelMerger) {
                    state.stereoChannelMerger = state.audioContext.createChannelMerger(2);
                }
                state.destNode.channelCount = 2;
                state.destNode.channelCountMode = 'explicit';
                state.micGainNode.connect(state.stereoChannelMerger, 0, 0);
                if (state.gainNode) state.gainNode.connect(state.stereoChannelMerger, 0, 1);
                state.stereoChannelMerger.connect(state.destNode);
                console.log("[REC] Stereo split: L=mic, R=music (grading).");
            } else if (isStreamingModeSetup && state.gainNode && state.micGainNode && state.systemStream) {
                // [V104] 스트리밍: 믹스 노드로 합쳐서 dest + 나중에 PCM 캡처 가능하게
                if (!state.mixGain) state.mixGain = state.audioContext.createGain();
                state.gainNode.connect(state.mixGain);
                state.micGainNode.connect(state.mixGain);
                state.mixGain.connect(state.destNode);
                console.log("[REC] Mix node connected (streaming PCM capture ready).");
            } else {
                if (state.micGainNode) {
                    state.micGainNode.connect(state.destNode);
                    console.log("[REC] Mic connected to destination.");
                }
                if (state.gainNode && state.systemStream) {
                    state.gainNode.connect(state.destNode);
                    console.log("[REC] System audio connected to destination.");
                }
            }
        }

        return true;
    }

    // [V99.1] Time Display Logic
    function updateTimeDisplay(currentTime, duration) {
        if (!elements.recTimeDisplay) return;
        const formatTime = (time) => {
            if (!time || isNaN(time)) return "00:00";
            const min = Math.floor(time / 60);
            const sec = Math.floor(time % 60);
            return `${min.toString().padStart(2, '0')}:${sec.toString().padStart(2, '0')}`;
        };
        elements.recTimeDisplay.innerText = `${formatTime(currentTime)} / ${formatTime(duration)}`;
    }

    // [V98.7] Visualizer Logic
    function drawWaveform() {
        if (!elements.visualizerCanvas) return;
        const canvas = elements.visualizerCanvas;
        const ctx = canvas.getContext('2d');
        const width = canvas.width;
        const height = canvas.height;
        ctx.fillStyle = 'rgba(0, 0, 0, 0.2)';
        ctx.fillRect(0, 0, width, height);
        const midY = height / 2;
        
        // 1. MR 파형 (Blue/Cyan)
        if (state.mrAnalyser) {
            const bufferLength = state.mrAnalyser.frequencyBinCount;
            const dataArray = new Uint8Array(bufferLength);
            state.mrAnalyser.getByteTimeDomainData(dataArray);
            ctx.lineWidth = 2;
            ctx.strokeStyle = '#00d2ff';
            ctx.shadowBlur = 5;
            ctx.shadowColor = '#00d2ff';
            ctx.beginPath();
            const sliceWidth = width * 1.0 / bufferLength;
            let x = 0;
            for (let i = 0; i < bufferLength; i++) {
                const v = (dataArray[i] / 128.0) - 1.0;
                const y = midY + (v * height * 1.2);
                if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
                x += sliceWidth;
            }
            ctx.lineTo(width, midY);
            ctx.stroke();
        }
        
        // 2. Mic 파형 (Yellow)
        if (state.micAnalyser) {
            const bufferLength = state.micAnalyser.frequencyBinCount;
            const dataArray = new Uint8Array(bufferLength);
            state.micAnalyser.getByteTimeDomainData(dataArray);
            ctx.lineWidth = 2;
            ctx.strokeStyle = '#ffdd00';
            ctx.shadowBlur = 8;
            ctx.shadowColor = '#ffdd00';
            ctx.beginPath();
            const sliceWidth = width * 1.0 / bufferLength;
            let x = 0;
            for (let i = 0; i < bufferLength; i++) {
                const v = (dataArray[i] / 128.0) - 1.0;
                const y = midY + (v * height * 1.5);
                if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
                x += sliceWidth;
            }
            ctx.lineTo(width, midY);
            ctx.stroke();
        }

        // 중앙 가이드 라인
        ctx.shadowBlur = 0;
        ctx.strokeStyle = 'rgba(255, 255, 255, 0.1)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(0, midY);
        ctx.lineTo(width, midY);
        ctx.stroke();
    }

    function updateLyricsSync(currentTime) {
        const lyrics = window.lyricsData;
        if (!lyrics || !lyrics.length) return;
        const offset = (typeof window.currentSyncOffset !== 'undefined') ? window.currentSyncOffset : 0.0;
        const t = currentTime - offset;
        let idx = -1;
        for (let i = 0; i < lyrics.length; i++) {
            if (t >= lyrics[i].time && (i === lyrics.length - 1 || t < lyrics[i+1].time)) {
                idx = i;
                break;
            }
        }
        if (idx !== -1 && idx !== lastLyricIdx) {
            lastLyricIdx = idx;
            const container = document.getElementById('lyrics-scroll-area');
            if (!container) return;
            container.querySelectorAll('.lyric-active').forEach(el => el.classList.remove('lyric-active'));
            const active = document.getElementById('line-' + idx);
            if (active) {
                active.classList.add('lyric-active');
                container.scrollTop = active.offsetTop - (container.offsetHeight / 2) + (active.offsetHeight / 2);
            }
        }
    }

    function startMeterAnimation() {
        const bufferLength = 256;
        const dataArrayMic = new Uint8Array(bufferLength);
        const dataArrayMr = new Uint8Array(bufferLength);
        
        function draw() {
            animationId = requestAnimationFrame(draw);
            drawWaveform();
            
            if (state.playSource && state.audioContext) {
                const currentTime = state.audioContext.currentTime - state.startTime;
                const duration = state.audioBuffer ? state.audioBuffer.duration : 0;
                const safeCurrent = Math.max(0, Math.min(currentTime, duration));
                updateTimeDisplay(safeCurrent, duration);
                updateLyricsSync(safeCurrent);
            } else if (elements.audioPlayer && !state.audioBuffer) {
                updateTimeDisplay(elements.audioPlayer.currentTime, elements.audioPlayer.duration);
            }

            let micHeight = 0;
            if (state.micAnalyser) {
                state.micAnalyser.getByteFrequencyData(dataArrayMic);
                let sum = 0;
                for(let i = 0; i < bufferLength; i++) sum += dataArrayMic[i];
                micHeight = Math.min(100, (sum / bufferLength / 64) * 100);
            }
            if (elements.meterMic) elements.meterMic.style.height = `${micHeight}%`;

            let mrHeight = 0;
            if (state.mrAnalyser) {
                state.mrAnalyser.getByteFrequencyData(dataArrayMr);
                let sum = 0;
                for(let i = 0; i < bufferLength; i++) sum += dataArrayMr[i];
                mrHeight = Math.min(100, (sum / bufferLength / 128) * 100);
            }
            if (elements.meterMr) elements.meterMr.style.height = `${mrHeight}%`;
        }
        draw();
    }

    // [V100.0] Start Recording
    async function startRecording() {
        if (state.isRecording) { stopRecording(); return; }

        console.log("[REC] Recording start requested...");
        try {
            const ready = await setupAudioContext(true);
            if (!ready) {
                console.error("[REC] AudioContext setup failed.");
                return;
            }
            
            // [V1.2] 스트리밍 모드가 아닐 때만 audioBuffer 필수 체크
            const isStreamingMode = elements.recordModeStreaming && elements.recordModeStreaming.checked;
            if (!isStreamingMode && !state.audioBuffer) {
                console.warn("[REC] AudioBuffer missing, trying to load from player source.");
                if(elements.audioPlayer.src) {
                    await loadAudioBuffer(elements.audioPlayer.src);
                } else {
                    alert("재생 중인 곡이나 로드된 파일이 없어 녹음을 시작할 수 없습니다.");
                    return;
                }
            }
            
            // 녹음 상태를 먼저 true로 설정하여 playBuffer가 destNode에 연결되도록 함
            state.isRecording = true;

            resetStudioState(); // 기존 데이터 초기화 및 UI 숨김

            const mimeType = getSupportedMimeType();
            console.log("[REC] Supported MIME Type:", mimeType);
            const options = mimeType ? { mimeType } : {};
            
            if (!state.destNode) {
                throw new Error("Audio destination node not created.");
            }

            // micGainNode가 이미 있다면 destNode에 다시 한번 확실히 연결 (스테레오 분리 시에는 merger에 이미 연결됨)
            if (!state.stereoChannelMerger && state.micGainNode && state.destNode) {
                state.micGainNode.connect(state.destNode);
            }

            state.recorder = new MediaRecorder(state.destNode.stream, options);
            
            state.recorder.ondataavailable = event => {
                if (event.data && event.data.size > 0) {
                    state.audioChunks.push(event.data);
                }
            };

        state.recorder.onstop = () => {
            const totalSize = state.audioChunks.reduce((s, c) => s + (c.size || 0), 0);
            console.log(`[REC] Recorder stopped. Chunks: ${state.audioChunks.length}, total bytes: ${totalSize}`);
            const blobType = mimeType || 'audio/webm';
            state.recordedBlob = new Blob(state.audioChunks, { type: blobType });
            // [V104] 스트리밍: PCM으로 만든 WAV가 있으면 그걸 써서 항상 온전한 파일로
            if (state.streamingWavBlob && state.streamingWavBlob.size > 0) {
                state.recordedBlob = state.streamingWavBlob;
                state.streamingWavBlob = null;
                console.log(`[REC] Using WAV blob (streaming): ${state.recordedBlob.size} bytes`);
            }
            if (state.isStreamingSession && state.recordedBlob.size >= 100) state.recordedBlobs.push(state.recordedBlob);
            else if (state.isStreamingSession && state.recordedBlob.size < 100) console.warn("[REC] Streaming blob too small (no/system audio?). Size:", state.recordedBlob.size);
            console.log(`[REC] Final Blob size: ${state.recordedBlob.size} bytes (Type: ${state.recordedBlob.type || blobType})`);
            if (state._onRecorderStoppedResolve) {
                state._onRecorderStoppedResolve();
                state._onRecorderStoppedResolve = null;
            }
            if (state.recordedBlob.size < 100) {
                alert("녹음된 데이터가 없거나 너무 작습니다. 마이크 권한과 소리 설정을 확인해 주세요.");
            } else if (!state.isStreamingSession) {
                state.recordedBlobs = [state.recordedBlob];
                showPostRecordActions();
            }
        };
            
            state.recorder.onerror = (e) => {
                console.error("[REC] MediaRecorder Error:", e.error);
                alert("녹음 중 오류 발생: " + e.error.message);
            };

            // [V1.3] 스트리밍 모드: 소리 감지 후 녹음 시작 / 일반 모드: 즉시 시작
            if (isStreamingMode) {
                // 미터 애니메이션은 먼저 시작해서 시스템 오디오 레벨이 보이게 함
                if (!animationId) startMeterAnimation();
                updateRecordButtonUI('waiting');
                console.log("[REC] Streaming mode: waiting for system audio...");
                openFloatPopup();
                waitForStreamingAudioAndRecord(mimeType, options);
            } else {
                state.recorder.start(1000);
                playBuffer(0);
                setVolumeBalance();
                if (!animationId) startMeterAnimation();
                updateRecordButtonUI('recording');
                console.log("[REC] Recording started successfully.");
            }

        } catch (err) {
            console.error("Recording Error:", err);
            state.isRecording = false;
            alert("녹음 시작 오류: " + err.message);
            cleanUpAudio();
        }
    }
    
    // [V98.6] Update Record Button UI
    function updateRecordButtonUI(status) {
        if (!elements.startRecordingBtn) return;
        const btnText = elements.startRecordingBtn.querySelector('#rec-btn-text');
        if (status === 'recording') {
            elements.startRecordingBtn.classList.add('recording');
            if(btnText) btnText.innerText = "녹음 중지 ( ■ )";
            elements.startRecordingBtn.style.background = '#ff0000';
        } else if (status === 'waiting') {
            // [V1.3] 소리 감지 대기 중
            elements.startRecordingBtn.classList.remove('recording');
            if(btnText) btnText.innerText = "🎵 음악 재생을 시작하세요...";
            elements.startRecordingBtn.style.background = '#7a5500';
            // 펄스 애니메이션 (CSS 없이 JS로)
            let pulse = true;
            state._pulseTimer = setInterval(() => {
                if (!elements.startRecordingBtn) return;
                elements.startRecordingBtn.style.opacity = pulse ? '0.7' : '1.0';
                pulse = !pulse;
            }, 600);
        } else {
            clearInterval(state._pulseTimer);
            elements.startRecordingBtn.style.opacity = '1.0';
            elements.startRecordingBtn.classList.remove('recording');
            if(btnText) btnText.innerText = "녹음 시작 ( ● )";
            elements.startRecordingBtn.style.background = '#cc0000';
        }
    }
    
    // [V1.3] 시스템 오디오 레벨 감지 후 녹음 시작
    function waitForStreamingAudioAndRecord(mimeType, options) {
        const THRESHOLD = 8;        // 0~255 스케일, 무음 판정 임계값
        const CONFIRM_FRAMES = 6;   // 연속 N프레임 이상 소리가 있어야 시작 (오탐 방지)
        let confirmedFrames = 0;
        state.streamingWaiting = true;

        function watch() {
            if (!state.streamingWaiting) return; // 취소됐으면 중단

            if (state.mrAnalyser) {
                const bufLen = state.mrAnalyser.frequencyBinCount;
                const data   = new Uint8Array(bufLen);
                state.mrAnalyser.getByteFrequencyData(data);
                const avg = data.reduce((s, v) => s + v, 0) / bufLen;

                if (avg > THRESHOLD) {
                    confirmedFrames++;
                    console.log(`[REC] Sound detected: avg=${avg.toFixed(1)}, confirmed=${confirmedFrames}/${CONFIRM_FRAMES}`);
                } else {
                    confirmedFrames = 0; // 연속이 끊기면 리셋
                }

                if (confirmedFrames >= CONFIRM_FRAMES) {
                    // 소리 확인 완료 → 오디오 그래프 확실히 연결 후 녹음 시작
                    state.streamingWaiting = false;
                    clearInterval(state._pulseTimer);
                    if (state.audioContext && state.audioContext.state === 'suspended') {
                        state.audioContext.resume();
                    }
                    if (state.gainNode && state.destNode && !state.mixGain && !state.stereoChannelMerger) {
                        try { state.gainNode.disconnect(state.destNode); } catch (_) {}
                        state.gainNode.connect(state.destNode);
                    }
                    if (state.micGainNode && state.destNode && !state.mixGain && !state.stereoChannelMerger) {
                        try { state.micGainNode.disconnect(state.destNode); } catch (_) {}
                        state.micGainNode.connect(state.destNode);
                    }
                    // [V104] 스트리밍: PCM 캡처 시작 → 나중에 WAV로 온전한 파일 생성
                    state.pcmChunks = [];
                    state.pcmChunksStereo = null;
                    state.streamingWavBlob = null;
                    if (state.stereoChannelMerger && state.audioContext.createScriptProcessor) {
                        try {
                            const sp = state.audioContext.createScriptProcessor(4096, 2, 2);
                            state.recordingScriptProcessor = sp;
                            state.stereoChannelMerger.connect(sp);
                            const silentGain = state.audioContext.createGain();
                            silentGain.gain.value = 0;
                            sp.connect(silentGain);
                            silentGain.connect(state.audioContext.destination);
                            state.pcmChunksStereo = [[], []];
                            sp.onaudioprocess = function(e) {
                                if (!state.recordingScriptProcessor || !state.pcmChunksStereo) return;
                                state.pcmChunksStereo[0].push(new Float32Array(e.inputBuffer.getChannelData(0)));
                                state.pcmChunksStereo[1].push(new Float32Array(e.inputBuffer.getChannelData(1)));
                            };
                        } catch (err) { console.warn("[REC] Stereo PCM capture start failed:", err); }
                    } else if (state.mixGain && state.audioContext.createScriptProcessor) {
                        try {
                            const sp = state.audioContext.createScriptProcessor(4096, 1, 1);
                            state.recordingScriptProcessor = sp;
                            state.mixGain.connect(sp);
                            const silentGain = state.audioContext.createGain();
                            silentGain.gain.value = 0;
                            sp.connect(silentGain);
                            silentGain.connect(state.audioContext.destination);
                            sp.onaudioprocess = function(e) {
                                if (!state.recordingScriptProcessor) return;
                                const input = e.inputBuffer.getChannelData(0);
                                state.pcmChunks.push(new Float32Array(input));
                            };
                        } catch (err) { console.warn("[REC] PCM capture start failed:", err); }
                    }
                    console.log("[REC] System audio confirmed. Starting MediaRecorder now.");
                    state.recorder.start(1000);
                    setVolumeBalance();
                    updateRecordButtonUI('recording');
                    updateFloatPopup('recording'); // [V1.3] 팝업 상태 업데이트
                    return; // watch 루프 종료
                }
            }

            state.streamingWatchId = requestAnimationFrame(watch);
        }

        state.streamingWatchId = requestAnimationFrame(watch);
    }
    
    function setVolumeBalance() {
        const value = parseFloat(elements.volumeBalanceSlider.value);
        const micVal = Math.round((1 - value) * 10);
        const mrVal = Math.round(value * 10);
        const display = document.getElementById('balance-display');
        if (display) display.innerText = `${micVal} : ${mrVal}`;
        if (state.micGainNode) state.micGainNode.gain.value = 1.0 - value;
        if (state.gainNode) state.gainNode.gain.value = value * (state.normalizationGain || 1);
    }
    
    function cleanUpAudio() {
        console.log("[REC] Cleaning up audio resources...");
        
        // Mic Stream 해제
        if (state.micStream) {
            state.micStream.getTracks().forEach(track => {
                track.stop();
                console.log(`[REC] Track ${track.kind} stopped.`);
            });
            state.micStream = null;
        }

        // [V1.2] 시스템 오디오 스트림 해제
        if (state.systemStream) {
            state.systemStream.getTracks().forEach(t => t.stop());
            state.systemStream = null;
        }
        
        // 노드 해제
        if (state.sourceNode) {
            try { state.sourceNode.disconnect(); } catch(e) {}
            state.sourceNode = null;
        }
        if (state.systemSourceNode) {
            try { state.systemSourceNode.disconnect(); } catch(e) {}
            state.systemSourceNode = null;
        }
        if (state.audioContext) {
            try { state.audioContext.suspend(); } catch(e) {}
        }
        if (state.recordingScriptProcessor) {
            try { state.recordingScriptProcessor.disconnect(); } catch(e) {}
            state.recordingScriptProcessor.onaudioprocess = null;
            state.recordingScriptProcessor = null;
        }
        state.pcmChunks = [];
        state.pcmChunksStereo = null;
        state.streamingWavBlob = null;
        if (state.mixGain) { try { state.mixGain.disconnect(); } catch(e) {} state.mixGain = null; }
        if (state.stereoChannelMerger) {
            try { state.micGainNode && state.micGainNode.disconnect(state.stereoChannelMerger); } catch(e) {}
            try { state.gainNode && state.gainNode.disconnect(state.stereoChannelMerger); } catch(e) {}
            try { state.stereoChannelMerger.disconnect(); } catch(e) {}
            state.stereoChannelMerger = null;
        }
        if(state.micGainNode) { try{ state.micGainNode.disconnect(); } catch(e){} state.micGainNode = null; }
        if(state.gainNode) { try{ state.gainNode.disconnect(); } catch(e){} state.gainNode = null; }
        if(state.masterGainNode) { try{ state.masterGainNode.disconnect(); } catch(e){} state.masterGainNode = null; }
        state.destNode = null;
        state.micAnalyser = null;
        state.mrAnalyser = null;
        
        if (animationId) cancelAnimationFrame(animationId);
        animationId = null;
        if (elements.meterMic) elements.meterMic.style.height = '0%';
        if (elements.meterMr) elements.meterMr.style.height = '0%';
        
        if (elements.previewBtn && (elements.previewBtn.innerText.includes("Stop") || elements.previewBtn.innerText.includes("중지"))) {
            elements.previewBtn.innerText = "▶ 미리듣기";
        }
    }

    // [V102.0] 스튜디오 내에서 방금 녹음한 곡 재생 (여러 곡이면 순서대로 + 시크/이전·다음 곡)
    function getRecordedList() {
        if (state.recordedBlobs && state.recordedBlobs.length > 0) return state.recordedBlobs;
        if (state.recordedBlob && state.recordedBlob.size >= 100) return [state.recordedBlob];
        return [];
    }

    function formatTime(sec) {
        if (sec == null || isNaN(sec)) return "0:00";
        const m = Math.floor(sec / 60);
        const s = Math.floor(sec % 60);
        return m + ":" + String(s).padStart(2, "0");
    }

    function updatePlaybackUI() {
        const list = getRecordedList();
        const idx = state.recordedPlayIndex;
        const audio = state.recordedPlayer;
        if (!elements.studioTrackInfo || !elements.studioSeekBar || !elements.studioTimeText) return;
        elements.studioTrackInfo.textContent = list.length ? (idx + 1) + "/" + list.length : "1/1";
        if (audio) {
            const cur = audio.currentTime;
            const dur = audio.duration;
            if (!isNaN(dur) && dur > 0) {
                elements.studioSeekBar.value = Math.round((cur / dur) * 100);
                elements.studioSeekBar.disabled = false;
            }
            elements.studioTimeText.textContent = formatTime(cur) + "/" + formatTime(isNaN(dur) ? 0 : dur);
        } else {
            elements.studioSeekBar.value = 0;
            elements.studioTimeText.textContent = "0:00/0:00";
        }
    }

    // [V102.3] 들어보기용: 서버에서 MP3로 변환해 재생 가능한 URL 반환 (저장 전에 들을 수 있게)
    function getRecordingFileExtension(blob) {
        const t = (blob.type || "").toLowerCase();
        if (t.includes("wav")) return "wav";
        if (t.includes("mp4") || t.includes("m4a")) return "m4a";
        if (t.includes("ogg")) return "ogg";
        return "webm";
    }
    function fetchPreviewMp3Blob(blob) {
        if (blob.size > 50 * 1024 * 1024) return Promise.reject(new Error("파일이 너무 커서 들어보기 변환이 어렵습니다. (50MB 제한)"));
        const formData = new FormData();
        formData.append("file", blob, "recording." + getRecordingFileExtension(blob));
        return fetch("/convert_to_mp3", { method: "POST", body: formData })
            .then(async (r) => {
                if (!r.ok) {
                    let msg = "서버 변환 실패 (" + r.status + ")";
                    try {
                        const j = await r.json();
                        if (j && j.error) {
                            msg = j.error.length > 400 ? j.error.slice(0, 400) + "…" : j.error;
                            if (r.status === 500) msg += "\n\n(배포 서버인 경우 해당 서버에 ffmpeg 설치 필요)";
                        }
                    } catch (_) {
                        try { const t = await r.text(); if (t && t.length) msg = msg + ": " + t.slice(0, 150); } catch (__) {}
                    }
                    throw new Error(msg);
                }
                return r.blob();
            });
    }

    function playRecordedTrackAtIndex(index) {
        const list = getRecordedList();
        if (index < 0 || index >= list.length) return;
        state.recordedPlayIndex = index;
        state._serverPreviewTriedForPlayback = false;
        if (state.recordedPlayer) {
            state.recordedPlayer.pause();
            state.recordedPlayer.src = "";
            if (state.recordedPlayer.parentNode) state.recordedPlayer.remove();
            if (state._recordedBlobUrl) URL.revokeObjectURL(state._recordedBlobUrl);
        }
        const blob = list[index];
        const canPlayDirect = document.createElement("audio").canPlayType(blob.type) && document.createElement("audio").canPlayType(blob.type) !== "no";

        function tryPlayWithUrl(url) {
            state._recordedBlobUrl = url;
            const audio = document.createElement("audio");
            audio.preload = "auto";
            audio.src = url;
            audio.style.display = "none";
            audio.setAttribute("playsinline", "true");
            document.body.appendChild(audio);
            state.recordedPlayer = audio;

            audio.addEventListener("timeupdate", updatePlaybackUI);
            audio.addEventListener("loadedmetadata", updatePlaybackUI);
            audio.addEventListener("error", () => {
                if (state._serverPreviewTriedForPlayback) {
                    if (elements.studioTimeText) elements.studioTimeText.textContent = "재생 불가";
                    if (!state._playbackErrorShown) {
                        state._playbackErrorShown = true;
                        alert("이 브라우저에서 재생할 수 없습니다. 저장 후 다른 플레이어로 들어보세요.");
                    }
                    if (audio.parentNode) audio.remove();
                    return;
                }
                state._serverPreviewTriedForPlayback = true;
                if (elements.studioTimeText) elements.studioTimeText.textContent = "재생 준비 중...";
                fetchPreviewMp3Blob(blob).then((mp3Blob) => {
                    const url2 = URL.createObjectURL(mp3Blob);
                    if (state._recordedBlobUrl) URL.revokeObjectURL(state._recordedBlobUrl);
                    audio.src = url2;
                    state._recordedBlobUrl = url2;
                    audio.load();
                    audio.play().catch(() => {});
                }).catch((err) => {
                    if (elements.studioTimeText) elements.studioTimeText.textContent = "재생 불가";
                    const s = elements.studioPlayRecordedBtn && elements.studioPlayRecordedBtn.querySelector("span");
                    if (s) s.innerText = "▶ 들어보기";
                    if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = "none";
                    if (!state._playbackErrorShown) {
                        state._playbackErrorShown = true;
                        alert("들어보기 준비 실패: " + (err.message || err));
                    }
                    if (audio.parentNode) audio.remove();
                });
            });
            audio.addEventListener("ended", () => {
                state._playbackErrorShown = false;
                if (index + 1 < list.length) {
                    playRecordedTrackAtIndex(index + 1);
                } else {
                    if (state._recordedBlobUrl) URL.revokeObjectURL(state._recordedBlobUrl);
                    state._recordedBlobUrl = null;
                    if (state.recordedPlayer && state.recordedPlayer.parentNode) state.recordedPlayer.remove();
                    state.recordedPlayer = null;
                    if (elements.studioPlayRecordedBtn) {
                        const s = elements.studioPlayRecordedBtn.querySelector("span");
                        if (s) s.innerText = "▶ 들어보기";
                    }
                    if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = "none";
                }
            });

            updatePlaybackUI();
            audio.play().catch((e) => {
                if (state._serverPreviewTriedForPlayback) {
                    if (elements.studioTimeText) elements.studioTimeText.textContent = "재생 불가";
                    const sx = elements.studioPlayRecordedBtn && elements.studioPlayRecordedBtn.querySelector("span");
                    if (sx) sx.innerText = "▶ 들어보기";
                    if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = "none";
                    if (!state._playbackErrorShown) {
                        state._playbackErrorShown = true;
                        alert("재생을 시작할 수 없습니다. 저장 후 다른 플레이어로 들어보세요.");
                    }
                    return;
                }
                state._serverPreviewTriedForPlayback = true;
                if (elements.studioTimeText) elements.studioTimeText.textContent = "재생 준비 중...";
                fetchPreviewMp3Blob(blob).then((mp3Blob) => {
                    const url2 = URL.createObjectURL(mp3Blob);
                    if (state._recordedBlobUrl) URL.revokeObjectURL(state._recordedBlobUrl);
                    audio.src = url2;
                    state._recordedBlobUrl = url2;
                    audio.load();
                    audio.play().catch(() => {});
                }).catch((err) => {
                    if (elements.studioTimeText) elements.studioTimeText.textContent = "재생 불가";
                    const s2 = elements.studioPlayRecordedBtn && elements.studioPlayRecordedBtn.querySelector("span");
                    if (s2) s2.innerText = "▶ 들어보기";
                    if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = "none";
                    if (!state._playbackErrorShown) {
                        state._playbackErrorShown = true;
                        alert("들어보기 준비 실패: " + (err.message || err));
                    }
                });
            });

            const span = elements.studioPlayRecordedBtn && elements.studioPlayRecordedBtn.querySelector("span");
            if (span) span.innerText = "⏸ 중단하기";
            if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = "flex";
        }

        if (!canPlayDirect) {
            if (elements.studioTimeText) elements.studioTimeText.textContent = "재생 준비 중...";
            const span = elements.studioPlayRecordedBtn && elements.studioPlayRecordedBtn.querySelector("span");
            if (span) span.innerText = "⏸ 중단하기";
            if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = "flex";
            fetchPreviewMp3Blob(blob)
                .then((mp3Blob) => URL.createObjectURL(mp3Blob))
                .then((url) => tryPlayWithUrl(url))
                .catch((err) => {
                    if (elements.studioTimeText) elements.studioTimeText.textContent = "재생 실패";
                    if (span) span.innerText = "▶ 들어보기";
                    if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = "none";
                    alert("들어보기 준비 실패: " + (err.message || err));
                });
            return;
        }

        tryPlayWithUrl(URL.createObjectURL(blob));
    }

    function playRecordedInStudio() {
        const list = getRecordedList();
        if (list.length === 0) {
            alert("재생할 녹음 데이터가 없습니다.");
            return;
        }

        const btn = elements.studioPlayRecordedBtn;
        const span = btn && btn.querySelector("span");

        if (state.recordedPlayer && !state.recordedPlayer.paused) {
            state.recordedPlayer.pause();
            if (span) span.innerText = "▶ 들어보기";
            return;
        }

        if (state.isRecording || state.micStream) cleanUpAudio();

        if (state.recordedPlayer && state.recordedPlayer.paused) {
            state.recordedPlayer.play()
                .then(() => {
                    if (span) span.innerText = "⏸ 중단하기";
                    if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = "flex";
                })
                .catch(() => {
                    // 재생 실패 시(NotSupportedError 등) 현재 곡을 서버 변환으로 다시 시도
                    const idx = state.recordedPlayIndex;
                    playRecordedTrackAtIndex(idx);
                });
            return;
        }

        state.recordedPlayIndex = 0;
        playRecordedTrackAtIndex(0);
    }

    function initStudioPlaybackControls() {
        const list = getRecordedList();
        if (!elements.studioSeekBar || !elements.studioPrevTrack || !elements.studioNextTrack) return;

        elements.studioSeekBar.addEventListener("input", function() {
            const audio = state.recordedPlayer;
            if (!audio || !audio.duration) return;
            const pct = parseInt(this.value, 10) / 100;
            audio.currentTime = pct * audio.duration;
        });

        elements.studioPrevTrack.addEventListener("click", function() {
            const list = getRecordedList();
            if (list.length === 0) return;
            const idx = state.recordedPlayIndex;
            if (idx > 0) playRecordedTrackAtIndex(idx - 1);
            else playRecordedTrackAtIndex(0);
        });

        elements.studioNextTrack.addEventListener("click", function() {
            const list = getRecordedList();
            if (list.length === 0) return;
            const idx = state.recordedPlayIndex;
            if (idx + 1 < list.length) playRecordedTrackAtIndex(idx + 1);
            else if (state.recordedPlayer) {
                state.recordedPlayer.pause();
                state.recordedPlayer.currentTime = state.recordedPlayer.duration;
            }
        });
    }

    function showResultModal() {
        if (state.recordedBlob) {
            const audioUrl = URL.createObjectURL(state.recordedBlob);
            if (elements.resultAudioPlayer) {
                elements.resultAudioPlayer.src = audioUrl;
            }
        }
        elements.resultModal.style.display = 'flex';
        if (elements.scoreResultText) elements.scoreResultText.innerHTML = '';
        
        if (elements.checkScoreBtn) {
            if (state.currentAudioSource === 'server') {
                elements.checkScoreBtn.disabled = false;
                elements.checkScoreBtn.style.opacity = 1;
                elements.checkScoreBtn.style.cursor = 'pointer';
            } else {
                elements.checkScoreBtn.disabled = true;
                elements.checkScoreBtn.style.opacity = 0.5;
                elements.checkScoreBtn.style.cursor = 'not-allowed';
                elements.checkScoreBtn.title = '점수 확인은 서버 라이브러리 곡만 지원됩니다.';
            }
        }
    }

    // [V102.1] 스튜디오 UI를 초기 상태로 리셋 (재녹음/저장완료 시)
    function resetStudioState() {
        state.audioChunks = [];
        state.recordedBlob = null;
        state.recordedBlobs = [];
        state.hasSaved = false;
        
        if (state.recordedPlayer) {
            state.recordedPlayer.pause();
            state.recordedPlayer = null;
        }
        
        if (elements.postRecordActions) elements.postRecordActions.style.display = 'none';
        if (elements.studioPlaybackControls) elements.studioPlaybackControls.style.display = 'none';
        if (elements.startRecordingBtn) elements.startRecordingBtn.style.display = 'flex';
        
        if (elements.studioPlayRecordedBtn) {
            const span = elements.studioPlayRecordedBtn.querySelector('span');
            if(span) span.innerText = "▶ 들어보기";
        }
        
        updateRecordButtonUI('idle');
        console.log("[REC] Studio state reset.");
    }
    
    // [V105.0] Discard Recording
    function discardRecording() {
        if(confirm("방금 녹음한 내용을 삭제하고 다시 하시겠습니까?")) {
            resetStudioState();
        }
    }

    // [V102.1] 녹음 완료 시 UI 업데이트 (Helper)
    function showPostRecordActions() {
        if(elements.postRecordActions) elements.postRecordActions.style.display = 'flex';
        if(elements.startRecordingBtn) elements.startRecordingBtn.style.display = 'none';
    }

    // [V102.1] 결과창을 닫고 데이터 초기화 여부 결정
    function closeResultModal() {
        elements.resultModal.style.display = 'none';
        
        // [BugFix] resultAudioPlayer 정리 (백그라운드 재생 방지)
        if (elements.resultAudioPlayer) {
            elements.resultAudioPlayer.pause();
            elements.resultAudioPlayer.src = "";
        }
        
        if (state.hasSaved) {
            resetStudioState();
            console.log("[REC] Saved & Reset. Ready for new recording.");
        } else {
            console.log("[REC] Modal closed without save. Data preserved.");
        }
    }

    function retryRecording() {
        elements.resultModal.style.display = 'none';
        if (elements.resultAudioPlayer) {
            elements.resultAudioPlayer.pause();
            elements.resultAudioPlayer.src = "";
        }
        resetStudioState();
        console.log("[REC] Retry: Studio is ready for another take.");
    }

    function exitFromResult() {
        elements.resultModal.style.display = 'none';
        if (elements.resultAudioPlayer) {
            elements.resultAudioPlayer.pause();
            elements.resultAudioPlayer.src = "";
        }
        closeRecordModal();
    }

    function saveRecordingToDevice(format = 'webm') {
        const list = getRecordedList();
        if (list.length === 0) return;
        const blobToSave = list[0];
        // [V102.2] 저장 성공 시에만 hasSaved = true (실패/취소 시 휴지통·들어보기·저장 화면 유지)

        // [V99.9] MP3: 1개만 변환 (여러 곡이면 첫 곡만)
        if (format === 'mp3') {
            if (blobToSave.size > 50 * 1024 * 1024) {
                alert("파일이 너무 커서 MP3 변환이 어렵습니다. (50MB 제한)");
                return;
            }
            const saveBtn = document.getElementById('save-to-device-mp3-btn');
            const originalText = saveBtn ? saveBtn.innerText : "MP3 저장";
            if(saveBtn) { saveBtn.disabled = true; saveBtn.innerText = "⏳ 변환 중..."; }
            const formData = new FormData();
            formData.append("file", blobToSave, "recording." + getRecordingFileExtension(blobToSave));
            fetch('/convert_to_mp3', { method: 'POST', body: formData })
                .then(async r => {
                    if (!r.ok) {
                        let msg = "서버 변환 실패";
                        try {
                            const j = await r.json();
                            if (j && j.error) msg = j.error;
                        } catch (_) {}
                        throw new Error(msg);
                    }
                    return r.blob();
                })
                .then(blob => {
                    const url = window.URL.createObjectURL(blob);
                    const a = document.createElement('a');
                    a.style.display = 'none';
                    a.href = url;
                    a.download = `recording_${new Date().getTime()}.mp3`;
                    document.body.appendChild(a);
                    a.click();
                    window.URL.revokeObjectURL(url);
                    document.body.removeChild(a);
                    state.hasSaved = true; // MP3 저장 성공 시에만
                })
                .catch(err => { alert("MP3 변환 오류: " + err.message); })
                .finally(() => { if(saveBtn) { saveBtn.disabled = false; saveBtn.innerText = originalText; } });
            return;
        }

        // WebM: 여러 곡이면 각각 저장 (녹음_1.webm, 녹음_2.webm ...)
        const base = new Date().toISOString().slice(0,19).replace(/[:T]/g, '-');
        list.forEach((blob, i) => {
            let ext = 'webm';
            if (blob.type.includes('ogg')) ext = 'ogg';
            else if (blob.type.includes('mp4')) ext = 'mp4';
            else if (blob.type.includes('mpeg')) ext = 'mp3';
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.style.display = 'none';
            a.href = url;
            a.download = list.length > 1 ? `jukebox_recording_${base}_${i + 1}.${ext}` : `jukebox_recording_${base}.${ext}`;
            document.body.appendChild(a);
            a.click();
            window.URL.revokeObjectURL(url);
            document.body.removeChild(a);
        });
        state.hasSaved = true; // WebM 저장 트리거 성공 시에만
    }
    
    // [V99.95] 전역 노출 (HTML onclick 접근용)
    window.saveRecordingToDevice = saveRecordingToDevice;

    // ─────────────────────────────────────────────
    // 채점하기 — scorer_v9.py 연동 (주크박스 Flask 서버 포트 5000 경유)
    // ─────────────────────────────────────────────

    async function checkScore() {
        if (!state.recordedBlob) return;

        // 버튼 비활성화
        if (elements.checkScoreBtn) {
            elements.checkScoreBtn.disabled = true;
            elements.checkScoreBtn.textContent = "⏳ 채점기 실행 중…";
        }

        try {
            // 녹음 파일 전송 (주크박스 Flask 서버 /launch-scorer 라우트)
            const formData = new FormData();
            formData.append("file", state.recordedBlob, "recording.wav");

            const res = await fetch(`/launch-scorer`, {
                method: "POST",
                body: formData,
                signal: AbortSignal.timeout(15000)
            });

            if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                throw new Error(err.error || `서버 오류 ${res.status}`);
            }

            const data = await res.json();
            console.log("[checkScore] scorer launched, pid:", data.pid);

            // 성공 안내
            if (elements.checkScoreBtn) {
                elements.checkScoreBtn.textContent = "✅ 채점기 열림";
                setTimeout(() => {
                    if (elements.checkScoreBtn) {
                        elements.checkScoreBtn.disabled = false;
                        elements.checkScoreBtn.textContent = "🎯 채점하기";
                    }
                }, 3000);
            }

        } catch (e) {
            console.error("[checkScore] error:", e);
            alert("채점기 실행 중 오류가 발생했습니다.\n\n" + e.message);
            if (elements.checkScoreBtn) {
                elements.checkScoreBtn.disabled = false;
                elements.checkScoreBtn.textContent = "🎯 채점하기";
            }
        }
    }


    // ─────────────────────────────────────────────
    // [V1.3] 스트리밍 플로팅 팝업 함수들
    // ─────────────────────────────────────────────

    /** 빈 전용 레이어만 생성(팝업은 넣지 않음). 레이어는 pointer-events:none, 팝업은 body 끝에 둬서 항상 보이게 */
    function ensureFloatOverlay() {
        if (elements.floatOverlay) return;
        const layer = document.createElement('div');
        layer.id = 'streaming-float-overlay';
        layer.setAttribute('style', [
            'position:fixed', 'left:0', 'top:0', 'right:0', 'bottom:0',
            'z-index:2147483646', 'pointer-events:none', 'display:none'
        ].map(s => s + ';').join(''));
        document.body.appendChild(layer);
        elements.floatOverlay = layer;
    }

    function openFloatPopup() {
        state.floatTotalSeconds  = 0;
        state.floatTrackCount    = 0;
        state.isStreamingSession = true;

        updateFloatTotal();
        updateFloatDoneBtn();
        updateFloatPopup('waiting');

        ensureFloatOverlay();
        if (elements.floatPopup) {
            elements.floatPopup.style.pointerEvents = 'auto';
            elements.floatPopup.style.display = 'block';
            elements.floatPopup.style.visibility = 'visible';
            document.body.appendChild(elements.floatPopup);
        }
        if (elements.floatPipBtn) {
            elements.floatPipBtn.style.display = document.pictureInPictureEnabled ? 'block' : 'none';
        }
        if (elements.floatOverlay) elements.floatOverlay.style.display = 'block';
        console.log("[FLOAT] Session started.");
    }

    function closeFloatPopup() {
        if (elements.floatOverlay) {
            elements.floatOverlay.style.display = 'none';
            elements.floatOverlay.style.pointerEvents = 'none';
        }
        if (elements.floatPopup) {
            elements.floatPopup.style.display = 'none';
            elements.floatPopup.style.visibility = 'hidden';
            elements.floatPopup.style.pointerEvents = 'none';
        }
        state.isStreamingSession = false;
        stopPiP();
    }

    // 누적 시간 표시 갱신
    function updateFloatTotal() {
        if (!elements.floatTotal) return;
        const t = state.floatTotalSeconds;
        const m = String(Math.floor(t / 60)).padStart(2, '0');
        const s = String(t % 60).padStart(2, '0');
        elements.floatTotal.innerText = `${m}:${s}`;
        if (elements.floatCount && state.floatTrackCount > 0) {
            elements.floatCount.innerText = `${state.floatTrackCount}곡`;
        }
    }

    // 완료 버튼 활성/비활성
    function updateFloatDoneBtn() {
        if (!elements.floatDone) return;
        const hasRecording = state.floatTrackCount > 0;
        elements.floatDone.style.background = hasRecording ? '#1a5c1a' : '#1a3a1a';
        elements.floatDone.style.color       = hasRecording ? '#fff'    : '#666';
        elements.floatDone.style.cursor      = hasRecording ? 'pointer' : 'not-allowed';
    }

    function updateFloatPopup(status) {
        if (!elements.floatPopup) return;

        if (status === 'waiting') {
            state.pipStatus = 'waiting';
            if (elements.floatStatus) {
                elements.floatStatus.style.color      = '#ffa500';
                elements.floatStatus.style.background = 'rgba(255,165,0,0.1)';
                elements.floatStatus.innerText = '🎵 음악을 재생하세요';
            }
            if (elements.floatTime) elements.floatTime.style.display = 'none';
            if (elements.floatBtn) {
                elements.floatBtn.style.background = '#7a5500';
                elements.floatBtn.innerText = '⏹ 대기 취소';
            }

        } else if (status === 'recording') {
            state.pipStatus = 'recording';
            if (elements.floatStatus) {
                elements.floatStatus.style.color      = '#ff4444';
                elements.floatStatus.style.background = 'rgba(255,0,0,0.1)';
                elements.floatStatus.innerText = '⏺ 녹음 중';
            }
            if (elements.floatTime) {
                elements.floatTime.style.display = 'block';
                elements.floatTime.innerText = '00:00';
            }
            if (elements.floatBtn) {
                elements.floatBtn.style.background = '#ff0000';
                elements.floatBtn.innerText = '■ 녹음 중지';
            }
            // 현재 곡 경과 시간 카운터
            clearInterval(state.floatTimerInterval);
            state.floatRecordStart = Date.now();
            state.floatTimerInterval = setInterval(() => {
                if (!elements.floatTime) return;
                const elapsed = Math.floor((Date.now() - state.floatRecordStart) / 1000);
                const m = String(Math.floor(elapsed / 60)).padStart(2, '0');
                const s = String(elapsed % 60).padStart(2, '0');
                elements.floatTime.innerText = `${m}:${s}`;
            }, 1000);

        } else if (status === 'stopped') {
            state.pipStatus = 'waiting';
            // 곡 하나 종료 → 누적 시간/곡 수 업데이트 후 대기 상태로 자동 복귀
            clearInterval(state.floatTimerInterval);
            const elapsed = state.floatRecordStart
                ? Math.floor((Date.now() - state.floatRecordStart) / 1000)
                : 0;
            state.floatTotalSeconds += elapsed;
            state.floatTrackCount++;
            updateFloatTotal();
            updateFloatDoneBtn();
            if (elements.floatTime) elements.floatTime.style.display = 'none';

            // 대기 상태로 자동 복귀 - 다음 곡 준비
            if (elements.floatStatus) {
                elements.floatStatus.style.color      = '#ffa500';
                elements.floatStatus.style.background = 'rgba(255,165,0,0.1)';
                elements.floatStatus.innerText = `🎵 다음 곡을 재생하세요`;
            }
            if (elements.floatBtn) {
                elements.floatBtn.style.background = '#7a5500';
                elements.floatBtn.innerText = '⏹ 대기 취소';
            }
            // 자동으로 다음 소리 감지 대기 시작
            restartStreamingWait();
        }
    }

    // 곡 중지 후 다음 소리 감지 대기 재시작
    function restartStreamingWait() {
        if (!state.isStreamingSession) return;
        // 오디오 컨텍스트는 유지된 상태 - 새 recorder만 준비
        console.log("[FLOAT] Restarting streaming wait for next track...");
        state.audioChunks = [];
        // recordedBlob는 유지 (이전 곡 블롭 보존 → 들어보기/저장용)

        const mimeType = getSupportedMimeType();
        const options  = mimeType ? { mimeType } : {};

        if (!state.destNode) {
            console.warn("[FLOAT] destNode gone, cannot restart.");
            return;
        }

        try {
            state.recorder = new MediaRecorder(state.destNode.stream, options);
            state.recorder.ondataavailable = event => {
                if (event.data && event.data.size > 0) state.audioChunks.push(event.data);
            };
            state.recorder.onstop = () => {
                const blobType = mimeType || 'audio/webm';
                state.recordedBlob = new Blob(state.audioChunks, { type: blobType });
                if (state.recordedBlob.size >= 100) state.recordedBlobs.push(state.recordedBlob);
                console.log(`[FLOAT] Track blob: ${state.recordedBlob.size} bytes`);
                if (state._onRecorderStoppedResolve) {
                    state._onRecorderStoppedResolve();
                    state._onRecorderStoppedResolve = null;
                }
            };
            state.recorder.onerror = (e) => {
                console.error("[FLOAT] MediaRecorder error:", e.error);
            };

            state.isRecording = true;
            updateRecordButtonUI('waiting');
            waitForStreamingAudioAndRecord(mimeType, options);
        } catch(e) {
            console.error("[FLOAT] Restart failed:", e);
        }
    }

    /** 스트리밍 대기만 취소 (세션 유지, PiP/팝업 공용) */
    function cancelStreamingWait() {
        state.streamingWaiting = false;
        if (state.streamingWatchId) {
            cancelAnimationFrame(state.streamingWatchId);
            state.streamingWatchId = null;
        }
        if (state._pulseTimer) clearInterval(state._pulseTimer);
        state.isRecording = false;
        updateRecordButtonUI('idle');
        if (elements.floatStatus) {
            elements.floatStatus.style.color      = '#888';
            elements.floatStatus.style.background = 'rgba(255,255,255,0.05)';
            elements.floatStatus.innerText = '⏸ 대기 취소됨';
        }
        if (elements.floatBtn) {
            elements.floatBtn.style.background = '#cc0000';
            elements.floatBtn.innerText = '● 녹음 시작';
        }
        console.log("[FLOAT] Wait cancelled. Session continues.");
    }

    function toggleFloatRecording() {
        if (state.streamingWaiting) {
            cancelStreamingWait();
            return;
        }
        if (state.isRecording) {
            stopRecording(); // → onstop → updateFloatPopup('stopped') → 자동 대기 복귀
        }
    }

    // ✅ 완료 버튼: 세션 종료 후 스튜디오로 복귀 (PiP/플로팅은 예외 없이 항상 정리)
    async function finishStreamingSession() {
        if (state.floatTrackCount === 0) return;
        try {
            if (state.isRecording) {
                const p = stopRecording();
                if (p && typeof p.then === 'function') await p; // 마지막 트랙 onstop으로 recordedBlob 설정될 때까지 대기
            }
            if (state.streamingWaiting) {
                state.streamingWaiting = false;
                if (state.streamingWatchId) cancelAnimationFrame(state.streamingWatchId);
            }
        } finally {
            state.isStreamingSession = false;
            closeFloatPopup(); // overlay·팝업·PiP 정리
        }
        showPostRecordActions();
        console.log(`[FLOAT] Session finished. ${state.floatTrackCount} tracks recorded.`);
    }

    // ─────────────────────────────────────────────
    // [V1.4] Picture-in-Picture — 탭을 바꿔도 항상 위에 떠 있게 (스트림 창 위에서 녹음 종료용)
    // ─────────────────────────────────────────────

    /** 팝업의 "항상 위에 띄우기 (PiP)" 버튼 클릭 시 호출. 사용자 제스처 직후라 PiP 허용됨. */
    async function openPiPFromButton() {
        try {
            await startPiP();
            if (elements.floatPopup) {
                elements.floatPopup.style.display = 'none';
                elements.floatPopup.style.visibility = 'hidden';
            }
            if (elements.floatOverlay) elements.floatOverlay.style.display = 'none';
        } catch (e) {
            console.warn("[PiP] openPiPFromButton failed:", e.message);
            alert("PiP를 열 수 없습니다.\n" + (e.message || e.name) + "\n\n이 탭의 팝업으로 계속 조작할 수 있습니다.");
        }
    }

    /** Document PiP: 실제 클릭 가능한 버튼이 있는 PiP 창 (Chrome 등 지원 시) */
    async function startDocumentPiP() {
        const api = window.documentPictureInPicture;
        if (!api || typeof api.requestWindow !== 'function') return false;
        if (state.docPipWindow && !state.docPipWindow.closed) return true;

        const pipWin = await api.requestWindow({ width: 300, height: 260 });
        state.docPipWindow = pipWin;

        const doc = pipWin.document;
        doc.title = 'JUKEBOX - 스트리밍 녹음';
        doc.body.style.cssText = 'margin:0;padding:12px;font-family:sans-serif;background:#0d0d0d;color:#eee;font-size:14px;';
        doc.body.innerHTML = [
            '<div style="text-align:center;margin-bottom:10px;color:#888;font-size:12px;">🎙 JUKEBOX · 스트리밍 녹음</div>',
            '<div id="pip-status" style="text-align:center;padding:8px;border-radius:8px;margin-bottom:8px;background:rgba(255,165,0,0.15);color:#ffa500;">🎵 음악을 재생하세요</div>',
            '<div id="pip-time" style="text-align:center;font-family:monospace;color:#00d2ff;margin-bottom:12px;">누적 00:00 · 0곡</div>',
            '<button id="pip-btn-stop" type="button" style="width:100%;padding:10px;margin-bottom:6px;border:none;border-radius:8px;background:#7a5500;color:#fff;font-weight:bold;cursor:pointer;">⏹ 대기 취소</button>',
            '<button id="pip-btn-done" type="button" style="width:100%;padding:10px;border:none;border-radius:8px;background:#1a3a1a;color:#666;font-weight:bold;cursor:not-allowed;">✅ 녹음 완료</button>'
        ].join('');

        function handlePipButton(target) {
            const stopBtn = (target.closest && target.closest('#pip-btn-stop')) || (target.id === 'pip-btn-stop' ? target : null);
            const doneBtn = (target.closest && target.closest('#pip-btn-done')) || (target.id === 'pip-btn-done' ? target : null);
            if (stopBtn && !stopBtn.disabled) {
                try {
                    if (state.streamingWaiting) cancelStreamingWait();
                    else if (state.isRecording) stopRecording();
                    else if (state.isStreamingSession && !state.isRecording) restartStreamingWait();
                } catch (err) { console.error(err); }
                return;
            }
            if (doneBtn && !doneBtn.disabled) {
                try {
                    if (state.floatTrackCount > 0) finishStreamingSession();
                } catch (err) { console.error(err); }
            }
        }
        let lastPipAction = 0;
        function onPipPointer(e) {
            const t = e.target;
            if (!t || !t.closest) return;
            const onStop = t.id === 'pip-btn-stop' || (t.closest && t.closest('#pip-btn-stop'));
            const onDone = t.id === 'pip-btn-done' || (t.closest && t.closest('#pip-btn-done'));
            if (!onStop && !onDone) return;
            e.preventDefault();
            e.stopPropagation();
            if (Date.now() - lastPipAction < 400) return;
            lastPipAction = Date.now();
            handlePipButton(t);
        }
        doc.body.addEventListener('pointerdown', onPipPointer, true);
        doc.body.addEventListener('click', onPipPointer, true);

        function updateDocPipContent() {
            if (!state.docPipWindow || state.docPipWindow.closed) return;
            const d = state.docPipWindow.document;
            const statusEl = d.getElementById('pip-status');
            const timeEl = d.getElementById('pip-time');
            const btnStop = d.getElementById('pip-btn-stop');
            const btnDone = d.getElementById('pip-btn-done');
            if (!statusEl || !timeEl) return;

            const totalM = String(Math.floor(state.floatTotalSeconds / 60)).padStart(2, '0');
            const totalS = String(state.floatTotalSeconds % 60).padStart(2, '0');
            timeEl.textContent = `누적 ${totalM}:${totalS} · ${state.floatTrackCount}곡`;

            if (state.pipStatus === 'recording') {
                statusEl.textContent = '⏺ 녹음 중';
                statusEl.style.background = 'rgba(255,0,0,0.15)';
                statusEl.style.color = '#ff4444';
                if (btnStop) { btnStop.textContent = '■ 녹음 중지'; btnStop.style.background = '#cc0000'; btnStop.disabled = false; btnStop.style.cursor = 'pointer'; }
            } else if (state.streamingWaiting) {
                statusEl.textContent = '🎵 음악을 재생하세요';
                statusEl.style.background = 'rgba(255,165,0,0.15)';
                statusEl.style.color = '#ffa500';
                if (btnStop) { btnStop.textContent = '⏹ 대기 취소'; btnStop.style.background = '#7a5500'; btnStop.disabled = false; btnStop.style.cursor = 'pointer'; }
            } else if (state.isStreamingSession && !state.isRecording) {
                statusEl.textContent = '⏸ 대기 취소됨';
                statusEl.style.background = 'rgba(255,255,255,0.05)';
                statusEl.style.color = '#888';
                if (btnStop) { btnStop.textContent = '● 다음 곡 대기'; btnStop.style.background = '#005a9e'; btnStop.disabled = false; btnStop.style.cursor = 'pointer'; }
            } else {
                if (btnStop) { btnStop.disabled = true; btnStop.style.cursor = 'not-allowed'; }
            }
            if (btnDone) {
                const has = state.floatTrackCount > 0;
                btnDone.disabled = !has;
                btnDone.style.background = has ? '#1a5c1a' : '#1a3a1a';
                btnDone.style.color = has ? '#fff' : '#666';
                btnDone.style.cursor = has ? 'pointer' : 'not-allowed';
            }
        }

        state.docPipUpdateInterval = setInterval(updateDocPipContent, 500);
        updateDocPipContent();

        pipWin.addEventListener('pagehide', () => {
            clearInterval(state.docPipUpdateInterval);
            state.docPipUpdateInterval = null;
            state.docPipWindow = null;
            if (state.isStreamingSession && elements.floatPopup) {
                elements.floatPopup.style.display = 'block';
                elements.floatPopup.style.visibility = 'visible';
                document.body.appendChild(elements.floatPopup);
                if (elements.floatOverlay) elements.floatOverlay.style.display = 'block';
            }
        });

        console.log("[PiP] Document PiP opened (clickable buttons).");
        return true;
    }

    async function startPiP() {
        try {
            // 1) Document PiP 우선 시도 (실제 클릭 가능한 버튼)
            try {
                const used = await startDocumentPiP();
                if (used) {
                    if (elements.floatPopup) { elements.floatPopup.style.display = 'none'; elements.floatPopup.style.visibility = 'hidden'; }
                    if (elements.floatOverlay) elements.floatOverlay.style.display = 'none';
                    return;
                }
            } catch (docPipErr) {
                console.warn("[PiP] Document PiP not available:", docPipErr.message);
            }

            // 2) 비디오 PiP 폴백 (캔버스 영상만 표시, 미디어 버튼은 브라우저에 따라 동작 안 할 수 있음)
            const videoEl = document.createElement('video');
            if (!document.pictureInPictureEnabled || typeof videoEl.requestPictureInPicture !== 'function') {
                throw new Error('Picture-in-Picture is not supported or disabled in this browser.');
            }
            if (document.pictureInPictureElement) {
                console.log("[PiP] Already in PiP, skip.");
                return;
            }

            // 캔버스 생성 (320x180 = 16:9)
            const canvas = document.createElement('canvas');
            canvas.width  = 320;
            canvas.height = 180;
            const ctx = canvas.getContext('2d');
            state.pipCanvas = canvas;
            state.pipCtx    = ctx;

            // [수정] 캔버스에 최소 1프레임을 그린 뒤 스트림 생성 (빈 스트림이면 PiP 거부됨)
            renderPiP();

            // 캔버스 → MediaStream → Video
            const stream = canvas.captureStream(10); // 10fps
            const video  = document.createElement('video');
            video.srcObject = stream;
            video.muted     = true;
            video.autoplay  = true;
            video.playsInline = true;
            video.style.position = 'fixed';
            video.style.opacity  = '0';
            video.style.pointerEvents = 'none';
            video.style.width  = '1px';
            video.style.height = '1px';
            document.body.appendChild(video);
            state.pipVideo = video;

            // captureStream은 즉시 준비됨 - 바로 play
            await video.play();
            console.log("[PiP] Video playing, readyState:", video.readyState);

            video.addEventListener('enterpictureinpicture', (e) => {
                const pipWin = e.pictureInPictureWindow;
                if (pipWin && pipWin.addEventListener) {
                    pipWin.addEventListener('resize', renderPiP);
                }
                console.log("[PiP] Entered PiP mode.");
            });
            video.addEventListener('leavepictureinpicture', () => {
                if (state.isStreamingSession && elements.floatPopup) {
                    elements.floatPopup.style.display = 'block';
                    elements.floatPopup.style.visibility = 'visible';
                    document.body.appendChild(elements.floatPopup);
                    if (elements.floatOverlay) elements.floatOverlay.style.display = 'block';
                }
            });

            // [수정] 비디오가 최소 1프레임 수신할 때까지 대기 후 PiP 요청 (빈 화면이면 브라우저가 PiP 거부)
            await new Promise((resolve, reject) => {
                const timeout = setTimeout(() => resolve(), 500); // 최대 500ms 후 진행
                if (video.readyState >= 2) {
                    clearTimeout(timeout);
                    resolve();
                    return;
                }
                video.addEventListener('loadeddata', () => {
                    clearTimeout(timeout);
                    resolve();
                }, { once: true });
            });
            await new Promise(r => setTimeout(r, 50)); // 한 프레임 전달 여유

            // PiP 모드 진입
            console.log("[PiP] Requesting PiP...");
            await video.requestPictureInPicture();
            console.log("[PiP] PiP request succeeded!");

            // [V1.4] MediaSession API로 PiP 창 하단 버튼 재정의
            if ('mediaSession' in navigator) {
                navigator.mediaSession.metadata = new MediaMetadata({
                    title: '스트리밍 녹음 중',
                    artist: 'Jukebox',
                    album: '녹음 컨트롤'
                });
                // ⏮ 이전 트랙 → 녹음 중지 (현재 곡 종료)
                navigator.mediaSession.setActionHandler('previoustrack', () => {
                    if (state.isRecording) {
                        stopRecording();
                    }
                });
                // ⏭ 다음 트랙 → 세션 완료 (스튜디오 복귀)
                navigator.mediaSession.setActionHandler('nexttrack', () => {
                    finishStreamingSession();
                });
                // ⏯ 재생/일시정지 → 대기 취소 or 재시작
                navigator.mediaSession.setActionHandler('play', () => {
                    if (!state.isRecording && !state.streamingWaiting && state.isStreamingSession) {
                        restartStreamingWait();
                    }
                });
                navigator.mediaSession.setActionHandler('pause', () => {
                    if (state.isRecording) stopRecording();
                    else if (state.streamingWaiting) {
                        state.streamingWaiting = false;
                        if (state.streamingWatchId) cancelAnimationFrame(state.streamingWatchId);
                        state.isRecording = false;
                        updateRecordButtonUI('idle');
                    }
                });
            }

            // PiP 성공 → 탭 내 팝업·레이어 완전히 숨겨서 PiP만 보이게
            if (elements.floatPopup) {
                elements.floatPopup.style.display = 'none';
                elements.floatPopup.style.visibility = 'hidden';
            }
            if (elements.floatOverlay) elements.floatOverlay.style.display = 'none';
            console.log("[PiP] Started successfully.");
            // 렌더 루프는 이미 첫 프레임 그릴 때 renderPiP()에서 시작됨

        } catch(err) {
            console.error("[PiP] startPiP failed:", err.name, err.message);
            console.error(err);
            // NotAllowedError: 사용자 제스처 없음 또는 브라우저/사이트 설정에서 PiP 비활성
            if (err.name === 'NotAllowedError') {
                console.warn("[PiP] NotAllowedError - use floating popup instead (e.g. user gesture required or PiP disabled).");
            }
            // PiP 실패 시 플로팅 팝업으로 fallback (openFloatPopup catch에서 처리)
            throw err;
        }
    }

    function stopPiP() {
        if (state.docPipUpdateInterval) {
            clearInterval(state.docPipUpdateInterval);
            state.docPipUpdateInterval = null;
        }
        if (state.docPipWindow && !state.docPipWindow.closed) {
            state.docPipWindow.close();
            state.docPipWindow = null;
        }
        if (state.pipAnimId) {
            cancelAnimationFrame(state.pipAnimId);
            state.pipAnimId = null;
        }
        if (document.pictureInPictureElement) {
            document.exitPictureInPicture().catch(() => {});
        }
        if (state.pipVideo) {
            state.pipVideo.remove();
            state.pipVideo = null;
        }
        state.pipCanvas = null;
        state.pipCtx    = null;
        if ('mediaSession' in navigator) {
            ['previoustrack', 'nexttrack', 'play', 'pause'].forEach(action => {
                try { navigator.mediaSession.setActionHandler(action, null); } catch(e) {}
            });
        }
    }

    function renderPiP() {
        const ctx    = state.pipCtx;
        const canvas = state.pipCanvas;
        if (!ctx || !canvas) return;

        const W = canvas.width;
        const H = canvas.height;

        // 배경
        ctx.fillStyle = '#0d0d0d';
        ctx.fillRect(0, 0, W, H);

        // 상단 타이틀
        ctx.fillStyle = '#555';
        ctx.font = 'bold 11px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('🎙 JUKEBOX · 스트리밍 녹음', W / 2, 16);
        ctx.fillStyle = '#ff9800';
        ctx.font = '10px sans-serif';
        ctx.fillText('※ 버튼이 안 먹히면 탭으로 돌아가 팝업에서 조작하세요', W / 2, 30);

        // 상태에 따라 색상/텍스트
        const status = state.pipStatus || 'waiting';
        let statusColor, statusText, btnColor, btnText;

        if (status === 'recording') {
            statusColor = '#ff4444';
            statusText  = '⏺  녹음 중';
            btnColor    = '#cc0000';
            btnText     = '■  녹음 중지';
            // 경과 시간
            if (state.floatRecordStart) {
                const elapsed = Math.floor((Date.now() - state.floatRecordStart) / 1000);
                const m = String(Math.floor(elapsed / 60)).padStart(2, '0');
                const s = String(elapsed % 60).padStart(2, '0');
                ctx.fillStyle = '#00d2ff';
                ctx.font = 'bold 28px monospace';
                ctx.textAlign = 'center';
                ctx.fillText(`${m}:${s}`, W / 2, 72);
            }
        } else {
            statusColor = '#ffa500';
            statusText  = '🎵  음악을 재생하세요';
            btnColor    = '#7a5500';
            btnText     = '⏹  대기 취소';
        }

        // 상태 텍스트
        ctx.fillStyle = statusColor;
        ctx.font = 'bold 14px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText(statusText, W / 2, status === 'recording' ? 100 : 72);

        // 누적 정보
        const totalM = String(Math.floor(state.floatTotalSeconds / 60)).padStart(2, '0');
        const totalS = String(state.floatTotalSeconds % 60).padStart(2, '0');
        ctx.fillStyle = '#666';
        ctx.font = '11px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText(`누적 ${totalM}:${totalS}  ·  ${state.floatTrackCount}곡`, W / 2, 120);

        // 중지/취소 버튼 영역
        const btnW = 120, btnH = 28, btnY = 132;
        const btnX1 = W / 2 - btnW - 6;
        ctx.fillStyle = btnColor;
        roundRect(ctx, btnX1, btnY, btnW, btnH, 6);
        ctx.fillStyle = '#fff';
        ctx.font = 'bold 12px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText(btnText, btnX1 + btnW / 2, btnY + 18);

        // 완료 버튼 영역
        const btnX2 = W / 2 + 6;
        const doneActive = state.floatTrackCount > 0;
        ctx.fillStyle = doneActive ? '#1a5c1a' : '#222';
        roundRect(ctx, btnX2, btnY, btnW, btnH, 6);
        ctx.fillStyle = doneActive ? '#fff' : '#555';
        ctx.font = 'bold 12px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('✅  녹음 완료', btnX2 + btnW / 2, btnY + 18);

        // 안내 문구
        // 하단 미디어 버튼 설명 (3등분 배치)
        const col1 = W * 1/6;
        const col2 = W * 3/6;
        const col3 = W * 5/6;
        const rowY  = H - 22;
        const descY = H - 8;

        // 버튼 아이콘
        ctx.font = 'bold 13px sans-serif';
        ctx.fillStyle = '#777';
        ctx.textAlign = 'center';
        ctx.fillText('⏮', col1, rowY);
        ctx.fillText('⏯', col2, rowY);
        ctx.fillText('⏭', col3, rowY);

        // 버튼 설명
        ctx.font = '9px sans-serif';
        ctx.fillStyle = '#555';
        ctx.fillText('녹음 중지', col1, descY);
        ctx.fillText('대기 재개', col2, descY);
        ctx.fillText('완료·복귀', col3, descY);

        // 구분선
        ctx.strokeStyle = '#222';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(10, H - 30);
        ctx.lineTo(W - 10, H - 30);
        ctx.stroke();

        state.pipAnimId = requestAnimationFrame(renderPiP);
    }

    // 둥근 사각형 헬퍼
    function roundRect(ctx, x, y, w, h, r) {
        ctx.beginPath();
        ctx.moveTo(x + r, y);
        ctx.lineTo(x + w - r, y);
        ctx.quadraticCurveTo(x + w, y, x + w, y + r);
        ctx.lineTo(x + w, y + h - r);
        ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
        ctx.lineTo(x + r, y + h);
        ctx.quadraticCurveTo(x, y + h, x, y + h - r);
        ctx.lineTo(x, y + r);
        ctx.quadraticCurveTo(x, y, x + r, y);
        ctx.closePath();
        ctx.fill();
    }

    // 드래그 이동 기능
    function initFloatDrag() {
        const popup = elements.floatPopup;
        const handle = elements.floatHandle;
        if (!popup || !handle) return;

        let startX, startY, startLeft, startTop;

        function onDragStart(e) {
            const touch = e.touches ? e.touches[0] : e;
            startX = touch.clientX;
            startY = touch.clientY;
            const rect = popup.getBoundingClientRect();
            startLeft = rect.left;
            startTop  = rect.top;
            document.addEventListener('mousemove', onDragMove);
            document.addEventListener('mouseup',   onDragEnd);
            document.addEventListener('touchmove', onDragMove, { passive: false });
            document.addEventListener('touchend',  onDragEnd);
        }

        function onDragMove(e) {
            e.preventDefault();
            const touch = e.touches ? e.touches[0] : e;
            const dx = touch.clientX - startX;
            const dy = touch.clientY - startY;
            const newLeft = Math.max(0, Math.min(window.innerWidth  - popup.offsetWidth,  startLeft + dx));
            const newTop  = Math.max(0, Math.min(window.innerHeight - popup.offsetHeight, startTop  + dy));
            popup.style.left  = newLeft + 'px';
            popup.style.top   = newTop  + 'px';
            popup.style.right = 'auto';
        }

        function onDragEnd() {
            document.removeEventListener('mousemove', onDragMove);
            document.removeEventListener('mouseup',   onDragEnd);
            document.removeEventListener('touchmove', onDragMove);
            document.removeEventListener('touchend',  onDragEnd);
        }

        handle.addEventListener('mousedown',  onDragStart);
        handle.addEventListener('touchstart', onDragStart, { passive: true });
    }

    // --- Entry Point ---
    window.onload = function() {
        initialize();
    };
})();
