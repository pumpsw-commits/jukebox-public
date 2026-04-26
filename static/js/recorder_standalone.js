/**
 * Jukebox 레코더 전용 페이지 — Max Recorder 스타일
 * 시스템 오디오 캡처, 침묵 감지 자동 트랙 분리, 곡별 미리듣기/삭제, 전체 저장
 */
(function() {
    'use strict';

    const SILENCE_THRESHOLD = 12;
    const SILENCE_SEC = 3;
    const SOUND_CONFIRM_FRAMES = 6;

    let state = {
        systemStream: null,
        audioContext: null,
        sourceNode: null,
        gainNode: null,
        analyser: null,
        destNode: null,
        recorder: null,
        audioChunks: [],
        isRecording: false,
        isWaitingForSound: false,
        watchId: null,
        silenceStart: null,
        confirmedFrames: 0,
        tracks: [],       // { id, blob, mimeType, durationSec, label }
        nextId: 1,
        playingIndex: null,
        playingAudio: null,
        controlWindow: null
    };

    const el = {
        status: document.getElementById('rec-status'),
        btnStart: document.getElementById('rec-btn-start'),
        btnSave: document.getElementById('rec-btn-save'),
        btnControl: document.getElementById('rec-btn-control'),
        listEmpty: document.getElementById('track-list-empty'),
        trackItems: document.getElementById('track-items')
    };

    function updateControlWindow() {
        if (!state.controlWindow || state.controlWindow.closed) return;
        try {
            state.controlWindow.postMessage({
                type: 'recorder_status',
                text: el.status ? el.status.textContent : '',
                isRecording: state.isRecording
            }, '*');
        } catch (e) { state.controlWindow = null; }
    }

    function openControlWindow() {
        if (state.controlWindow && !state.controlWindow.closed) {
            state.controlWindow.focus();
            return;
        }
        var url = (window.location.origin || '') + '/recorder/control';
        state.controlWindow = window.open(url, 'jukebox_recorder_control', 'width=280,height=120,scrollbars=no,resizable=yes');
        if (state.controlWindow) setTimeout(updateControlWindow, 300);
    }

    function getMimeType() {
        const types = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
        for (const t of types) {
            if (MediaRecorder.isTypeSupported(t)) return t;
        }
        return '';
    }

    function formatDuration(sec) {
        if (sec == null || sec !== sec || !isFinite(sec) || sec < 0) return '--:--';
        const m = Math.floor(sec / 60);
        const s = Math.floor(sec % 60);
        return m + ':' + (s < 10 ? '0' : '') + s;
    }

    function updateStatus(text) {
        if (el.status) el.status.textContent = text;
        updateControlWindow();
    }

    function renderTrackList() {
        if (!el.trackItems || !el.listEmpty) return;
        const list = state.tracks;
        el.listEmpty.style.display = list.length ? 'none' : 'block';
        el.trackItems.innerHTML = list.map((t, i) => {
            const dur = formatDuration(t.durationSec);
            const label = t.label || ('트랙 ' + String(i + 1).padStart(2, '0'));
            const isPlaying = state.playingIndex === i;
            return (
                '<div class="track-item" data-index="' + i + '">' +
                '<div class="track-actions">' +
                '<button type="button" class="track-btn play-btn ' + (isPlaying ? 'playing' : '') + '" data-action="play" title="재생/일시정지">' + (isPlaying ? '⏸' : '▶') + '</button>' +
                '<button type="button" class="track-btn stop-btn" data-action="stop" title="재생 중지">⏹</button>' +
                '<button type="button" class="track-btn save-btn" data-action="save" title="이 곡만 저장">💾</button>' +
                '<button type="button" class="track-btn del-btn" data-action="delete" title="목록에서 삭제">🗑</button>' +
                '</div>' +
                '<span class="label">' + escapeHtml(label) + '</span>' +
                '<span class="duration">' + dur + '</span>' +
                '</div>'
            );
        }).join('');

        el.btnSave.disabled = list.length === 0;

        el.trackItems.querySelectorAll('.track-item').forEach(row => {
            var idx = parseInt(row.dataset.index, 10);
            row.querySelector('[data-action="play"]').addEventListener('click', () => togglePlay(idx));
            row.querySelector('[data-action="stop"]').addEventListener('click', () => stopPreview());
            row.querySelector('[data-action="save"]').addEventListener('click', () => saveOneTrack(idx));
            row.querySelector('[data-action="delete"]').addEventListener('click', () => removeTrack(idx));
        });
    }

    function escapeHtml(s) {
        const div = document.createElement('div');
        div.textContent = s;
        return div.innerHTML;
    }

    function getBlobDuration(blob, mimeType) {
        return new Promise((resolve) => {
            const url = URL.createObjectURL(blob);
            const audio = new Audio();
            audio.addEventListener('loadedmetadata', () => {
                URL.revokeObjectURL(url);
                resolve(audio.duration);
            });
            audio.addEventListener('error', () => {
                URL.revokeObjectURL(url);
                resolve(null);
            });
            audio.src = url;
        });
    }

    function addTrack(blob, mimeType) {
        if (!blob || blob.size < 500) return;
        const id = state.nextId++;
        const track = { id, blob, mimeType, durationSec: null, label: '트랙 ' + String(state.tracks.length + 1).padStart(2, '0') };
        state.tracks.push(track);
        getBlobDuration(blob, mimeType).then((sec) => {
            track.durationSec = sec;
            renderTrackList();
        });
        renderTrackList();
    }

    function removeTrack(index) {
        if (index < 0 || index >= state.tracks.length) return;
        if (state.playingIndex === index) stopPreview();
        state.tracks.splice(index, 1);
        renderTrackList();
    }

    function saveOneTrack(index) {
        var list = state.tracks;
        if (index < 0 || index >= list.length) return;
        var t = list[index];
        var ext = (t.mimeType || '').indexOf('webm') >= 0 ? 'webm' : 'ogg';
        var name = 'track_' + String(index + 1).padStart(3, '0') + '.' + ext;
        var url = URL.createObjectURL(t.blob);
        var a = document.createElement('a');
        a.href = url;
        a.download = name;
        a.click();
        setTimeout(function() { URL.revokeObjectURL(url); }, 5000);
    }

    function stopPreview() {
        if (state.playingAudio) {
            state.playingAudio.pause();
            state.playingAudio = null;
        }
        state.playingIndex = null;
        renderTrackList();
    }

    function togglePlay(index) {
        if (state.playingIndex === index) {
            stopPreview();
            return;
        }
        stopPreview();
        const t = state.tracks[index];
        if (!t || !t.blob) return;
        const url = URL.createObjectURL(t.blob);
        const audio = new Audio(url);
        audio.addEventListener('ended', () => {
            URL.revokeObjectURL(url);
            state.playingIndex = null;
            state.playingAudio = null;
            renderTrackList();
        });
        state.playingAudio = audio;
        state.playingIndex = index;
        audio.play().catch(() => {});
        renderTrackList();
    }

    function finalizeCurrentTrack() {
        if (!state.recorder || state.audioChunks.length === 0) return;
        const mime = state.recorder.mimeType || 'audio/webm';
        const blob = new Blob(state.audioChunks, { type: mime });
        addTrack(blob, mime);
        state.audioChunks = [];
    }

    function startNewRecorder() {
        if (!state.destNode) return;
        const mime = getMimeType();
        const options = mime ? { mimeType: mime } : {};
        try {
            state.recorder = new MediaRecorder(state.destNode.stream, options);
            state.recorder.ondataavailable = (e) => {
                if (e.data && e.data.size > 0) state.audioChunks.push(e.data);
            };
            state.recorder.onstop = () => {
                const mimeType = state.recorder.mimeType || 'audio/webm';
                const blob = new Blob(state.audioChunks, { type: mimeType });
                if (blob.size >= 500) addTrack(blob, mimeType);
                state.audioChunks = [];
                if (state.isRecording) {
                    state.isWaitingForSound = true;
                    updateStatus('다음 곡 소리 나올 때까지 대기 중…');
                    runSoundWaitLoop();
                }
            };
            state.recorder.onerror = (e) => console.error('[Recorder] MediaRecorder error:', e.error);
            // start()는 호출하는 쪽(onstop / 소리 감지 tick)에서만 한 번 호출 (이중 start 방지)
        } catch (err) {
            console.error('[Recorder] startNewRecorder failed:', err);
        }
    }

    function runSilenceWatch() {
        if (!state.isRecording || !state.analyser) return;

        const data = new Uint8Array(state.analyser.frequencyBinCount);

        function tick() {
            if (!state.isRecording) return;

            state.analyser.getByteFrequencyData(data);
            const avg = data.reduce((s, v) => s + v, 0) / data.length;

            if (avg > SILENCE_THRESHOLD) {
                state.silenceStart = null;
                state.confirmedFrames = Math.min(state.confirmedFrames + 1, SOUND_CONFIRM_FRAMES);
            } else {
                state.confirmedFrames = 0;
                if (state.silenceStart == null) state.silenceStart = Date.now();
                const silentSec = (Date.now() - state.silenceStart) / 1000;
                if (silentSec >= SILENCE_SEC && state.recorder && state.recorder.state === 'recording') {
                    state.silenceStart = null;
                    state.recorder.stop();
                }
            }

            state.watchId = requestAnimationFrame(tick);
        }

        state.watchId = requestAnimationFrame(tick);
    }

    function runSoundWaitLoop() {
        if (!state.isWaitingForSound || !state.analyser) return;
        const data = new Uint8Array(state.analyser.frequencyBinCount);

        function tick() {
            if (!state.isWaitingForSound) return;

            state.analyser.getByteFrequencyData(data);
            const avg = data.reduce((s, v) => s + v, 0) / data.length;

            if (avg > SILENCE_THRESHOLD) {
                state.confirmedFrames++;
                if (state.confirmedFrames >= SOUND_CONFIRM_FRAMES) {
                    state.isWaitingForSound = false;
                    updateStatus('녹음 중 — 침묵이 ' + SILENCE_SEC + '초 이어지면 자동으로 다음 곡으로 나뉩니다.');
                    startNewRecorder();
                    if (state.recorder && state.recorder.state !== 'recording') state.recorder.start(1000);
                    runSilenceWatch();
                    return;
                }
            } else {
                state.confirmedFrames = 0;
            }

            state.watchId = requestAnimationFrame(tick);
        }

        state.watchId = requestAnimationFrame(tick);
    }

    async function startRecording() {
        if (state.isRecording) return;

        if (!state.systemStream) {
            try {
                updateStatus('화면/오디오 공유를 선택해 주세요…');
                state.systemStream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
                const audioTracks = state.systemStream.getAudioTracks();
                if (audioTracks.length === 0) {
                    state.systemStream.getTracks().forEach(t => t.stop());
                    state.systemStream = null;
                    updateStatus('시스템 오디오를 공유해 주세요. (공유 창에서 "시스템 오디오 공유" 체크)');
                    alert('시스템 오디오가 공유되지 않았습니다.\n공유 창 하단의 "시스템 오디오 공유"를 선택해 주세요.');
                    return;
                }
            } catch (err) {
                console.error(err);
                updateStatus('대기 중');
                alert('캡처에 실패했습니다: ' + (err.message || err));
                return;
            }

            state.audioContext = new (window.AudioContext || window.webkitAudioContext)();
            state.sourceNode = state.audioContext.createMediaStreamSource(state.systemStream);
            state.gainNode = state.audioContext.createGain();
            state.analyser = state.audioContext.createAnalyser();
            state.analyser.fftSize = 1024;
            state.destNode = state.audioContext.createMediaStreamDestination();

            state.sourceNode.connect(state.gainNode);
            state.gainNode.connect(state.analyser);
            state.gainNode.connect(state.destNode);
        }

        if (state.audioContext.state === 'suspended') await state.audioContext.resume();

        state.isRecording = true;
        state.audioChunks = [];
        state.isWaitingForSound = true;
        state.confirmedFrames = 0;
        state.silenceStart = null;
        if (el.btnStart) {
            el.btnStart.textContent = '⏹ 녹음 중지';
            el.btnStart.classList.add('recording');
        }
        updateStatus('소리 감지 중… 재생을 시작하세요.');
        runSoundWaitLoop();
    }

    function stopRecording() {
        if (!state.isRecording) return;

        state.isRecording = false;
        state.isWaitingForSound = false;
        if (state.watchId) {
            cancelAnimationFrame(state.watchId);
            state.watchId = null;
        }

        if (state.recorder && state.recorder.state === 'recording') {
            state.recorder.stop();
        } else if (state.recorder && state.recorder.state !== 'inactive') {
            state.recorder.stop();
        } else {
            if (state.audioChunks.length > 0) {
                const mime = getMimeType() || 'audio/webm';
                const blob = new Blob(state.audioChunks, { type: mime });
                if (blob.size >= 500) addTrack(blob, mime);
            }
            state.audioChunks = [];
        }

        if (el.btnStart) {
            el.btnStart.textContent = '⏺ 녹음 시작';
            el.btnStart.classList.remove('recording');
        }
        updateStatus('대기 중 — 녹음할 준비가 되면 아래에서 시작하세요.');
    }

    function saveAll() {
        const list = state.tracks;
        if (list.length === 0) return;
        list.forEach((t, i) => {
            const ext = (t.mimeType || '').indexOf('webm') >= 0 ? 'webm' : 'ogg';
            const name = 'track_' + String(i + 1).padStart(3, '0') + '.' + ext;
            const url = URL.createObjectURL(t.blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = name;
            a.click();
            setTimeout(() => URL.revokeObjectURL(url), 5000);
        });
        updateStatus('저장 완료: ' + list.length + '개 트랙을 다운로드했습니다.');
    }

    window.addEventListener('message', function(e) {
        var d = e.data;
        if (!d || d.type !== 'recorder_control') return;
        if (d.action === 'start') startRecording();
        else if (d.action === 'stop') stopRecording();
        else if (d.action === 'ping') updateControlWindow();
    });

    if (el.btnStart) el.btnStart.addEventListener('click', () => {
        if (state.isRecording) stopRecording();
        else startRecording();
    });
    if (el.btnSave) el.btnSave.addEventListener('click', saveAll);
    if (el.btnControl) el.btnControl.addEventListener('click', openControlWindow);

    renderTrackList();
    updateStatus('대기 중 — 녹음할 준비가 되면 아래에서 시작하세요.');
    openControlWindow();
})();
