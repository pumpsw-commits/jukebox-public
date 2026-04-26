// [Batch Manager Logic]
        let batchPollTimer = null;
        
        function openBatchModal() {
            document.getElementById('drop-tools').style.display = 'none';
            document.getElementById('batch-modal').style.display = 'flex';
            
            // 안전하게 현재 경로 가져오기
            let currentPath = "";
            try {
                let disp = document.getElementById('root-display');
                if(disp) currentPath = disp.innerText;
            } catch(e) {}
            
            document.getElementById('batch-input-path').value = currentPath;
            
            // 상태 초기화
            document.getElementById('batch-log').innerHTML = "";
            document.getElementById('batch-bar').style.width = "0%";
            document.getElementById('batch-status-text').innerText = "Ready";
            document.getElementById('batch-suc').innerText = "0";
            document.getElementById('batch-skip').innerText = "0";
            document.getElementById('batch-fail').innerText = "0";
            
            stopBatchUI();
        }
        
        function startBatchUpdate() {
            let path = document.getElementById('batch-input-path').value;
            if(!path) return alert("경로를 입력하세요.");
            
            // 버튼 상태 변경
            const btnStart = document.getElementById('btn-batch-start');
            btnStart.disabled = true;
            btnStart.style.opacity = "0.5";
            btnStart.innerText = "작업 중...";
            btnStart.style.cursor = "not-allowed";
            
            document.getElementById('btn-batch-stop').style.display = 'block';
            
            fetch('/admin/api/tools/batch_start', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({path: path})
            }).then(r => r.json()).then(d => {
                if(d.success) pollBatchStatus();
                else {
                    alert("Error: " + d.msg);
                    stopBatchUI();
                }
            });
        }
        
        function stopBatchUpdate() {
            fetch('/admin/api/tools/batch_stop').then(() => {
                alert("작업이 중지되었습니다.");
                stopBatchUI();
            });
        }
        
        function runAssetMerge() {
            if(!confirm("구형 DB(assets)의 데이터를 신형 DB(song_assets)로 통합하시겠습니까?")) return;
            fetch('/admin/api/tools/merge_assets', {method:'POST'}).then(r=>r.json()).then(d=>{
                alert("통합 완료: " + d.count + "개 항목 처리됨");
            });
        }

        function stopBatchUI() {
            const btnStart = document.getElementById('btn-batch-start');
            btnStart.disabled = false;
            btnStart.style.opacity = "1.0";
            btnStart.innerText = "작업 시작";
            btnStart.style.display = 'block';
            btnStart.style.cursor = "pointer";
            
            document.getElementById('btn-batch-stop').style.display = 'none';
            if(batchPollTimer) clearTimeout(batchPollTimer);
        }
        
        function pollBatchStatus() {
            fetch('/admin/api/tools/batch_status').then(r => r.json()).then(d => {
                // UI 업데이트
                const pct = d.total > 0 ? (d.current / d.total * 100) : 0;
                document.getElementById('batch-bar').style.width = pct + '%';
                document.getElementById('batch-status-text').innerText = `${d.current}/${d.total} (${pct.toFixed(1)}%)`;
                document.getElementById('batch-suc').innerText = d.success;
                document.getElementById('batch-skip').innerText = d.skipped;
                document.getElementById('batch-fail').innerText = d.failed;
                
                const coreDiv = document.getElementById('batch-cores');
                if (d.core_status && coreDiv) {
                    coreDiv.innerHTML = d.core_status.map((status, i) => 
                        `<div style="background:#333; padding:5px; font-size:0.75rem; text-align:center; border-radius:3px; color:${status==='Done'?'#4caf50':(status==='IDLE'?'#888':'#fff')}">C${i+1}: ${status}</div>`
                    ).join('');
                }

                const logWin = document.getElementById('batch-log');
                if (d.log && d.log.length > 0) {
                    logWin.innerHTML = d.log.map(l => `<div>${l}</div>`).join('');
                    logWin.scrollTop = logWin.scrollHeight;
                }

                if(!d.is_running) {
                    // 작업 종료 처리
                    if (d.total > 0) {
                         document.getElementById('batch-bar').style.width = '100%'; // 강제 100%
                         
                         // 상세 통계 메시지 구성
                         let statMsg = `[작업 완료]\n\n총 파일 처리: ${d.total}개\n`;
                         statMsg += `성공: ${d.success} / 스킵: ${d.skipped} / 실패: ${d.failed}\n`;
                         
                         if(d.db_stats) {
                             statMsg += `\n[DB 신규 추가 내역]\n`;
                             statMsg += `🎵 곡 정보(Songs): ${d.db_stats.songs}건\n`;
                             statMsg += `💿 마스터 정보: ${d.db_stats.masters}건\n`;
                             statMsg += `🎤 아티스트: ${d.db_stats.artists}명\n`;
                             statMsg += `📀 앨범: ${d.db_stats.albums}개\n`;
                             statMsg += `📝 가사/자산: ${d.db_stats.lyrics}건`;
                         }
                         
                         // 팝업 중복 방지
                         if(!window.batchAlertShown) {
                             window.batchAlertShown = true;
                             setTimeout(() => {
                                 alert(statMsg);
                                 stopBatchUI();
                                 window.batchAlertShown = false;
                             }, 100);
                         }
                    } else {
                        stopBatchUI();
                    }
                } else {
                    batchPollTimer = setTimeout(pollBatchStatus, 1000);
                }
            }).catch(e => {
                console.error("Poll Error:", e);
                // 에러 발생 시에도 재시도 (멈춤 방지)
                batchPollTimer = setTimeout(pollBatchStatus, 2000);
            });
        }

        let playlist = []; let cores = SYSTEM_CORES;
        let lastEditorIndex = -1; let dragSourceIndex = -1;
        let lastClickTime = 0; let lastClickTarget = null;
        let currentLoadedFilePath = "";
        let storageSelectedItem = null;
        let lastSelectedExplorerPath = "";
        
        let isWebPlaying = false; 
        let currentPlayIndex = 0;
        let syncedLyrics = []; 
        let isSyncedMode = false;
        let currentMusicPath = "";

        window.onload = function() { 
            checkRoot(); 
            initResizer();
            uiTab('s'); 
        };

        function uiTab(mode) {
            document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            document.querySelectorAll('.view-section').forEach(v => v.classList.remove('active'));
            document.getElementById('tab-btn-' + mode).classList.add('active');
            document.getElementById('view-' + mode).classList.add('active');
            if(mode === 'e' && document.getElementById('tree-v212').innerHTML === "") {
                loadDrivesV212();
            }
        }

        async function checkRoot() {
            const res = await fetch('/admin/api/config/get'); const d = await res.json();
            document.getElementById('root-display').innerText = d.path || "(not configured — set in jukebox_path_config.json)";
            refreshStV212();
        }

        async function changeStorageRoot() {
            const p = prompt("통합 저장 폴더 경로:", document.getElementById('root-display').innerText);
            if(p) { 
                const res = await fetch('/admin/api/config/set', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:p})});
                const d = await res.json(); if(d.status==='ok') { document.getElementById('root-display').innerText = p; refreshStV212(); }
            }
        }

        function toggleTools() { const m = document.getElementById('drop-tools'); m.style.display = m.style.display==='none'?'block':'none'; }
        
        async function igniteV212() {
            const t = prompt("스캔할 경로:"); if(!t) return;
            document.getElementById('overlay-v212').style.display='flex';
            document.getElementById('ui-scan').style.display='flex'; document.getElementById('ui-report').style.display='none';
            const mon = document.getElementById('v212-core-monitor'); mon.innerHTML = '';
            for(let i=0; i<cores; i++) mon.innerHTML += `<div id="c-line-${i}" style="font-family:monospace; font-size:11px; padding:4px 10px; background:rgba(255,255,255,0.05); border-left:5px solid #3b82f6; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">C-${i+1}: IDLE</div>`;

            fetch('/admin/api/scan/start', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:t})})
            .catch(e => { alert('스캔 시작 실패: ' + e); document.getElementById('overlay-v212').style.display='none'; });

            // 즉시 시작 메시지 표시
            const pmsg = document.getElementById('scan-phase-msg');
            if(pmsg) pmsg.innerText = '📂 스캔 시작 중...';
            const logBox = document.getElementById('scan-log-box');
            if(logBox) logBox.innerHTML = `<div>대상: ${t}</div><div>스캔 중...</div>`;

            // 100ms 후 첫 폴링, 이후 300ms 간격으로 상태 확인
            let _scanDone = false;
            function _pollScan() {
                if (_scanDone) return;
                fetch('/admin/api/scan/status').then(r => r.json()).then(d => {
                    if (d.is_finished && !_scanDone) {
                        _scanDone = true;
                        // 단계 표시 완료
                        _updatePhaseUI('done', d);
                        showReportV212(d);
                    } else if (d.is_running) {
                        _updatePhaseUI(d.phase || 'scan', d);
                        setTimeout(_pollScan, 300);
                    } else {
                        setTimeout(_pollScan, 200);
                    }
                }).catch(() => setTimeout(_pollScan, 500));
            }

            function _updatePhaseUI(phase, d) {
                const el = (id) => document.getElementById(id);
                // 스탯 업데이트
                if(el('s-tot'))  el('s-tot').innerText  = (d.total_scanned||0).toLocaleString();
                if(el('s-new'))  el('s-new').innerText  = (d.new_added||0).toLocaleString();
                if(el('s-upd'))  el('s-upd').innerText  = (d.updated||0).toLocaleString();
                if(el('s-del'))  el('s-del').innerText  = (d.deleted||0).toLocaleString();
                if(el('s-skip')) el('s-skip').innerText = (d.skipped_count||0).toLocaleString();
                if(el('s-time')) el('s-time').innerText = d.elapsed_time || '00:00:00';

                const phTotal   = d.phase_total   || 0;
                const phCurrent = d.phase_current || 0;
                const phPct = phTotal > 0 ? Math.min(100, Math.round(phCurrent / phTotal * 100)) : 0;

                // 단계 하이라이트 (scan → db → done)
                const phases = ['scan', 'db', 'done'];
                const phaseIdx = phases.indexOf(phase);
                phases.forEach((p, i) => {
                    const btn = el('ph-' + p);
                    if (!btn) return;
                    if (i < phaseIdx) {
                        btn.style.background = '#0f2d1a'; btn.style.color = '#34d399';
                    } else if (i === phaseIdx) {
                        btn.style.background = '#1a3a1a'; btn.style.color = '#6ee7b7';
                        btn.style.boxShadow = '0 0 8px rgba(52,211,153,0.4)';
                    } else {
                        btn.style.background = '#111'; btn.style.color = '#555';
                        btn.style.boxShadow = 'none';
                    }
                });

                // 단계 메시지 + 진행바
                const msgs = {
                    scan: `📂 디스크 스캔 중... ${(d.total_scanned||0).toLocaleString()}개 발견`,
                    db:   `💾 DB 저장 중... ${phCurrent.toLocaleString()} / ${phTotal.toLocaleString()} (${phPct}%)`,
                    done: `✅ 완료`
                };
                if(el('scan-phase-msg')) el('scan-phase-msg').innerText = msgs[phase] || '';

                // 메인 바: 디스크 스캔
                if(el('v212-bar')) el('v212-bar').style.width = (d.progress_pct||0) + '%';
                if(el('v212-pct-inner')) el('v212-pct-inner').innerText = (d.progress_pct||0) + '%';

                // 서브 바: DB 저장 진행률
                if(el('v212-phase-bar')) {
                    el('v212-phase-bar').style.width = (phase === 'scan' ? 0 : phPct) + '%';
                    el('v212-phase-bar').style.background = phase === 'done' ? '#34d399' : '#60a5fa';
                }

                // 코어 모니터
                if (phase === 'scan' && d.core_details) {
                    d.core_details.forEach((p, i) => {
                        const cEl = el('c-line-' + i);
                        if (cEl && p !== "IDLE") cEl.innerText = `C-${i+1}: ${p}`;
                    });
                } else if (phase === 'db') {
                    for (let i = 0; i < cores; i++) {
                        const cEl = el('c-line-' + i);
                        if (cEl) cEl.innerText = `C-${i+1}: 💾 DB 저장 중...`;
                    }
                }

                // 스캔 로그
                if (d.scan_log && d.scan_log.length && el('scan-log-box')) {
                    el('scan-log-box').innerHTML = d.scan_log.map(l => `<div>${l}</div>`).join('');
                }
            }
            setTimeout(_pollScan, 100);
        }

        function showReportV212(d) {
            document.getElementById('ui-scan').style.display='none';
            document.getElementById('ui-report').style.display='block';
            const added   = (d.new_added    || 0).toLocaleString();
            const scanned = (d.total_scanned|| 0).toLocaleString();
            const updated = (d.updated      || 0).toLocaleString();
            const deleted = (d.deleted      || 0).toLocaleString();
            const skipped = (d.skipped_count|| 0).toLocaleString();
            const elapsed = d.elapsed_time  || '00:00:00';
            const logHtml = (d.scan_log && d.scan_log.length)
                ? `<div style='margin-top:12px; font-size:13px; color:#aaa; text-align:left;'>${d.scan_log.join('<br>')}</div>` : '';
            const errHtml = d.error
                ? `<br><span style="color:#f87171;">❌ 오류: ${d.error}</span>` : '';
            document.getElementById('report-text').innerHTML =
                `대상: <b>${d.target_info}</b><br><br>` +
                `📂 총 스캔: ${scanned} 개<br>` +
                `<span style='color:#34d399'>✅ 신규 추가: ${added} 곡</span><br>` +
                `<span style='color:#60a5fa'>🔄 메타 업데이트: ${updated} 곡</span><br>` +
                `<span style='color:#fb7185'>🗑 삭제 처리: ${deleted} 곡</span><br>` +
                `<span style='color:#9ca3af'>⏩ 변경 없음: ${skipped} 곡</span><br>` +
                `<hr style='border:0; border-top:1px solid #444; margin:10px 0;'>` +
                `⏱ 소요 시간: ${elapsed}` + errHtml + logHtml;
        }

        async function v212purge() {
            if(!confirm("무결성 정밀 검사를 시작하시겠습니까?")) return;
            await fetch('/admin/api/tools/purge', {method:'POST'}); alert("최적화 완료!");
        }

        async function migrateToDB() {
            if(!confirm("파일 이름은 바꾸지 않고, DB에만 표준화된 정보를 등록합니다.\n기존 가사/해설 파일도 모두 DB로 수집됩니다. 시작할까요?")) return;
            const res = await fetch('/admin/api/tools/migrate_db', {method:'POST'});
            const d = await res.json();
            alert(d.processed + "개의 항목이 DB 표준화 완료되었습니다.");
        }

        function escapeAttr(s) {
            if(!s) return '';
            return String(s).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
        }
        async function refreshStV212() {
            const res = await fetch('/admin/api/storage/list'); const d = await res.json();
            let h = '';
            if(d.is_sub) {
                const parentPath = (d.parent || '').replace(/\\/g,'/');
                h += `<div class="data-row" data-id="st-up" data-path="${escapeAttr(parentPath)}" data-type="DIR">⬆ .. (상위 폴더)</div>`;
            }
            d.items.forEach((i, idx) => {
                const path = (i.path || '').replace(/\\/g,'/');
                h += `<div class="data-row" data-id="st-item-${idx}" data-path="${escapeAttr(path)}" data-type="${escapeAttr(i.type)}">${i.type==='DIR'?'📁':'📜'} ${escapeAttr(i.name)}</div>`;
            });
            document.getElementById('storage-v212').innerHTML = h;
            document.getElementById('storage-v212').querySelectorAll('.data-row').forEach(row => {
                row.addEventListener('click', onStorageRowSingleClick);
                row.addEventListener('dblclick', onStorageRowDblClick);
            });
            storageSelectedItem = null;
        }
        function onStorageRowSingleClick(e) {
            const row = e.currentTarget;
            const path = row.getAttribute('data-path');
            const type = row.getAttribute('data-type') || '';
            onFocusItem(e, row);
            storageSelectedItem = path ? { path: path, type: type } : null;
            playlist = [];
            document.getElementById('title-v212').innerText = "♬ 플레이리스트 에디터 (항목 선택됨)";
            renderEditV212();
        }
        function onStorageRowDblClick(e) {
            e.preventDefault();
            const row = e.currentTarget;
            const path = row.getAttribute('data-path');
            const type = row.getAttribute('data-type') || '';
            if ((type === 'DIR' || type === 'FILE') && path) navStV212(path, type);
        }

        function winAtomicClear() {
            playlist = [];
            const storageRows = document.getElementById('storage-v212').querySelectorAll('.data-row');
            storageRows.forEach(r => r.classList.remove('selected'));
            storageSelectedItem = null;
            document.getElementById('title-v212').innerText = "♬ 플레이리스트 에디터 (신규 작성 중)";
            renderEditV212();
        }

        function onFocusStorageItem(e, el, path, type) {
            onFocusItem(e, el);
            storageSelectedItem = path ? { path: path, type: type } : null;
            playlist = [];
            document.getElementById('title-v212').innerText = "♬ 플레이리스트 에디터 (항목 선택됨)";
            renderEditV212();
        }

        async function winSmartAutoGenerate() {
            if(!lastSelectedExplorerPath) {
                alert("좌측 트리에서 자동 생성할 '음원 폴더'를 먼저 선택하세요.");
                uiTab('e'); return; 
            }
            if(!confirm("구조를 분석하여 클래식 박스셋 전용 지능형 계층 변환을 시작합니다.\n대상: " + lastSelectedExplorerPath)) return;
            
            const res = await fetch('/admin/api/win/auto-gen-smart-flat-classic', {
                method:'POST', 
                headers:{'Content-Type':'application/json'}, 
                body:JSON.stringify({path: lastSelectedExplorerPath})
            });
            const d = await res.json();
            refreshStV212();
            if (d.count && d.count > 0) {
                alert("자동 생성 완료: " + d.count + "개 플레이리스트가 생성되었습니다.");
            } else if (d.created_folder) {
                var extra = (d.debug && d.debug.top_items !== undefined) ? "\n(서버가 해당 경로에서 항목 " + d.debug.top_items + "개, 음원 " + (d.debug.top_music || 0) + "개 인식)" : "";
                alert((d.msg ? d.msg + "\n\n" : "") + "폴더 '" + d.created_folder + "'가 보관소에 생성되었습니다." + extra);
            } else {
                var hint = (d.debug && d.debug.top_items !== undefined) ? " 서버 인식: 항목 " + d.debug.top_items + "개, 음원 " + (d.debug.top_music || 0) + "개." : "";
                alert(d.msg || ("생성된 항목이 없습니다." + hint + " 좌측에서 폴더를 클릭해 선택한 뒤 자동생성을 누르세요."));
            }
        }

        async function winNewFolder() {
            const name = prompt("새 폴더 이름:");
            if(name) {
                const res = await fetch('/admin/api/win/new-folder', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name: name})});
                const d = await res.json(); if(d.status==='ok') refreshStV212();
            }
        }

        async function winDeleteSelected() {
            if(!storageSelectedItem) { alert("삭제할 대상을 선택하세요."); return; }
            if(!confirm("영구 삭제하시겠습니까?\n대상: " + storageSelectedItem.path)) return;
            const res = await fetch('/admin/api/win/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path: storageSelectedItem.path, type: storageSelectedItem.type})});
            const d = await res.json(); if(d.status==='ok') refreshStV212();
        }

        async function navStV212(p, t) {
            if(t!=='FILE') { 
                await fetch('/admin/api/storage/nav', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:p})}); 
                playlist = []; renderEditV212(); refreshStV212(); 
                currentLoadedFilePath = "";
            }
            else { 
                const res = await fetch(`/admin/api/playlist/load?path=${encodeURIComponent(p)}&t=${new Date().getTime()}`); 
                const d = await res.json(); playlist = d.songs; currentLoadedFilePath = p;
                document.getElementById('title-v212').innerText = "♬ 편집 중: " + p.split(/[\\/]/).pop(); 
                renderEditV212(); 
            }
        }

        async function loadDrivesV212() {
            const res = await fetch('/admin/api/explorer/drives'); const d = await res.json();
            document.getElementById('tree-v212').innerHTML = d.map(v => createTreeNode(v.replace(/\\/g,'/'), '💾 ' + v, 0)).join('');
        }

        function createTreeNode(path, name, level) {
            return `<div class="tree-node-row" data-path="${path}" data-level="${level}" onclick="onNodeClick(event, this)"><div class="tree-indent" style="width:${level*15}px"></div><div class="tree-toggle" onclick="onToggleNode(event, this)">+</div><div class="tree-name">${name}</div></div><div class="tree-children" style="display:none;"></div>`;
        }

        async function onToggleNode(e, el) {
            e.stopPropagation(); const row = el.parentElement; const children = row.nextElementSibling;
            if(children.style.display === 'block') { children.style.display = 'none'; el.innerText = '+'; } 
            else {
                const path = row.dataset.path; const level = parseInt(row.dataset.level) + 1;
                const res = await fetch(`/admin/api/explorer/list?path=${encodeURIComponent(path)}`); const d = await res.json();
                children.innerHTML = d.folders.map(f => createTreeNode(f.path.replace(/\\/g,'/'), '📁 ' + f.name, level)).join('');
                children.style.display = 'block'; el.innerText = '-';
            }
        }

        async function onNodeClick(e, el) {
            document.querySelectorAll('.tree-node-row').forEach(r => r.classList.remove('selected')); el.classList.add('selected');
            lastSelectedExplorerPath = el.dataset.path;
            const res = await fetch(`/admin/api/explorer/list?path=${encodeURIComponent(lastSelectedExplorerPath)}`); const d = await res.json();
            document.getElementById('files-v212').innerHTML = d.files.map((f, i) => `<div class="data-row" data-id="file-item-${i}" data-path="${f.path.replace(/\\/g,'/')}" onclick="onFileItemClick(event, this)" draggable="true" ondragstart="onDragFile(event, '${f.path.replace(/\\/g,'/')}', -1)">🎵 ${f.name}</div>`).join('');
        }

        function onFocusItem(e, el) { 
            const parent = el.closest('.viewport'); parent.querySelectorAll('.data-row').forEach(r => r.classList.remove('selected')); el.classList.add('selected'); 
        }

        function onFileItemClick(e, el) {
            onFocusItem(e, el); const now = new Date().getTime(); const timesince = now - lastClickTime;
            if (timesince < 350 && lastClickTarget === el.getAttribute('data-id')) { addV212(el.getAttribute('data-path')); lastClickTime = 0; } 
            else { lastClickTime = now; lastClickTarget = el.getAttribute('data-id'); }
        }

        function onDragFile(e, path, idx) { e.dataTransfer.setData("text/plain", path); dragSourceIndex = idx; }

        function onDropToEditor(e) { 
            e.preventDefault(); const path = e.dataTransfer.getData("text/plain"); const targetRow = e.target.closest('.data-row');
            const targetIndex = targetRow ? parseInt(targetRow.dataset.index) : playlist.length;
            if (dragSourceIndex !== -1) { const item = playlist.splice(dragSourceIndex, 1)[0]; playlist.splice(targetIndex, 0, item); dragSourceIndex = -1; } 
            else if (path) { playlist.splice(targetIndex, 0, path); }
            renderEditV212();
        }

        function addV212(p) { if(p) { playlist.push(p); renderEditV212(); } }

        function renderEditV212() {
            document.getElementById('editor-v212').innerHTML = playlist.map((p,i) => `<div class="data-row" data-id="ed-item-${i}" data-index="${i}" data-path="${p}" draggable="true" ondragstart="onDragFile(event, '${p}', ${i})" ondragover="event.preventDefault(); this.classList.add('drag-over')" ondragleave="this.classList.remove('drag-over')" ondrop="this.classList.remove('drag-over')" onclick="onEditorClick(event, this, ${i})"><span style="width:30px; color:#999; flex:none;">${i+1}</span><span style="overflow:hidden; text-overflow:ellipsis;">${p.split(/[\\/]/).pop()}</span></div>`).join('');
            if (lastEditorIndex >= playlist.length) lastEditorIndex = playlist.length - 1;
        }

        function onEditorClick(e, el, idx) {
            if(isWebPlaying) {
                playWebSong(idx);
            } else {
                const rows = document.getElementById('editor-v212').querySelectorAll('.data-row');
                if (e.ctrlKey) el.classList.toggle('selected');
                else if (e.shiftKey && lastEditorIndex !== -1) {
                    const start = Math.min(lastEditorIndex, idx); const end = Math.max(lastEditorIndex, idx);
                    rows.forEach((r, i) => { if (i >= start && i <= end) r.classList.add('selected'); else if (!e.ctrlKey) r.classList.remove('selected'); });
                } else { rows.forEach(r => r.classList.remove('selected')); el.classList.add('selected'); }
                lastEditorIndex = idx; document.getElementById('editor-v212').focus();
            }
        }

        function onEditorKeyDown(e) {
            if (playlist.length === 0) return;
            const rows = document.getElementById('editor-v212').querySelectorAll('.data-row');
            let sel = []; rows.forEach((r, i) => { if(r.classList.contains('selected')) sel.push(i); });
            if (e.key === "Delete") removeSelected();
            else if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
                e.preventDefault(); if (sel.length === 0) return;
                if (e.key === "ArrowUp") { if (sel[0] === 0) return; sel.forEach(idx => { let it = playlist.splice(idx, 1)[0]; playlist.splice(idx - 1, 0, it); }); }
                else if (e.key === "ArrowDown") { if (sel[sel.length - 1] === playlist.length - 1) return; for (let i = sel.length - 1; i >= 0; i--) { let idx = sel[i]; let it = playlist.splice(idx, 1)[0]; playlist.splice(idx + 1, 0, it); } }
                renderEditV212();
                const nRows = document.getElementById('editor-v212').querySelectorAll('.data-row');
                sel.forEach(idx => { nRows[e.key === "ArrowUp" ? idx - 1 : idx + 1].classList.add('selected'); });
                lastEditorIndex = e.key === "ArrowUp" ? lastEditorIndex - 1 : lastEditorIndex + 1; nRows[lastEditorIndex].scrollIntoView({ block: 'nearest' });
            }
            else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault(); let nextIdx = lastEditorIndex === -1 ? 0 : (e.key === "ArrowDown" ? lastEditorIndex + 1 : lastEditorIndex - 1);
                if (nextIdx >= 0 && nextIdx < playlist.length) { if (!e.shiftKey) rows.forEach(r => r.classList.remove('selected')); rows[nextIdx].classList.add('selected'); lastEditorIndex = nextIdx; rows[nextIdx].scrollIntoView({ block: 'nearest' }); }
            }
        }

        function removeSelected() { const rows = document.getElementById('editor-v212').querySelectorAll('.data-row'); let newList = []; rows.forEach((r, i) => { if(!r.classList.contains('selected')) newList.push(playlist[i]); }); playlist = newList; renderEditV212(); }

        function initResizer() {
            const resizer = document.getElementById('exp-resizer'), top = document.getElementById('tree-v212'), container = document.getElementById('explorer-split-container');
            resizer.addEventListener('mousedown', (e) => {
                const sY = e.clientY, sH = top.offsetHeight;
                const onM = (e) => { let nH = sH + e.clientY - sY; if(nH > 50 && nH < container.offsetHeight - 50) top.style.flex = "0 0 " + nH + "px"; };
                const onU = () => { document.removeEventListener('mousemove', onM); document.removeEventListener('mouseup', onU); };
                document.addEventListener('mousemove', onM); document.addEventListener('mouseup', onU);
            });
        }

        async function searchV212() {
            const q = document.getElementById('q-v212').value; const res = await fetch(`/admin/api/search?q=${encodeURIComponent(q)}`); const d = await res.json(); 
            document.getElementById('res-v212').innerHTML = d.map((i,idx) => `<div class="data-row" data-id="res-item-${idx}" data-path="${i.path}" onclick="onFileItemClick(event, this)" draggable="true" ondragstart="onDragFile(event, '${i.path}', -1)">🎵 ${i.name}</div>`).join('');
        }

        async function v212Save(ov) {
            let tp = (ov && currentLoadedFilePath) ? currentLoadedFilePath : prompt("파일명(.m3u):"); if(!tp) return; if(!tp.endsWith(".m3u")) tp+=".m3u";
            await fetch('/admin/api/playlist/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({full_path:tp,songs:playlist,overwrite:ov})}); alert("저장됨"); refreshStV212();
        }
        
        function playV212WebStart() {
            if(playlist.length===0) return alert("재생할 목록이 비어있습니다.");
            document.getElementById('play-btn-text').style.display='none';
            document.getElementById('web-player-control').style.display='flex';
            document.getElementById('footer-control').style.height='auto';
            isWebPlaying = true;
            playWebSong(0);
        }
        function playPrevSong() { if(currentPlayIndex > 0) playWebSong(currentPlayIndex - 1); }
        function playNextSong() { if(currentPlayIndex < playlist.length - 1) playWebSong(currentPlayIndex + 1); }

        let currentPitch = 0; // 서버 사이드 피치 값

        function playWebSong(idx) {
            if(idx >= playlist.length) return;
            currentPlayIndex = idx;
            currentPitch = 0; // 곡 바뀌면 키 초기화
            updatePitchUI();
            
            const rows = document.querySelectorAll('#editor-v212 .data-row');
            rows.forEach(r => r.classList.remove('selected'));
            if(rows[idx]) { rows[idx].classList.add('selected'); rows[idx].scrollIntoView({block: 'nearest'}); }

            const path = playlist[idx];
            currentMusicPath = path;
            document.getElementById('player-title').innerText = "🎵 " + path.split(/[\\/]/).pop();

            const audio = document.getElementById('audio-engine');
            // 초기 로딩 시 pitch=0
            const streamUrl = `/admin/stream_music?path=${encodeURIComponent(path)}&pitch=0&_t=${Date.now()}`;
            
            audio.pause();
            audio.removeAttribute('src');
            audio.load();
            audio.currentTime = 0;
            
            setTimeout(() => {
                audio.src = streamUrl;
                audio.load();
                const playPromise = audio.play();
                if (playPromise !== undefined) {
                    playPromise.catch(error => { console.log("Play interrupted:", error); });
                }
            }, 50);

            uiTab('l');
            document.getElementById('lyrics-view').innerHTML = "가사 로딩 중... (웹 검색 실패 시 AI 청음 시도)";
            
            fetch(`/admin/get_lyrics?path=${encodeURIComponent(path)}`).then(r=>r.json()).then(d=>{
                handleLyricsResponse(d);
            });
        }

        // [New] 키 조절 함수
        function changePitch(delta) {
            currentPitch += delta;
            updatePitchUI();
            
            const audio = document.getElementById('audio-engine');
            const curTime = audio.currentTime; // 현재 재생 위치 저장
            const isPaused = audio.paused;
            
            // 오디오 소스 갱신 (서버에 pitch 파라미터 전달) + 타임스탬프 캐시 무력화
            const streamUrl = `/admin/stream_music?path=${encodeURIComponent(currentMusicPath)}&pitch=${currentPitch}&_t=${Date.now()}`;
            
            audio.pause();
            audio.src = streamUrl;
            audio.load();
            
            audio.onloadeddata = () => {
                audio.currentTime = curTime; // 위치 복구
                if(!isPaused) audio.play();
            };
        }
        
        function updatePitchUI() {
             const disp = document.getElementById('server-pitch-display');
             if(disp) {
                 const sign = currentPitch > 0 ? "+" : "";
                 disp.innerText = sign + currentPitch;
                 disp.style.color = currentPitch !== 0 ? "#ffeb3b" : "#00d2ff";
             }
        }

        function setTempo(val) {
            const audio = document.getElementById('audio-engine');
            if(audio) {
                const rate = parseFloat(val);
                audio.playbackRate = rate;
                
                // Display Update
                const disp = document.getElementById('tempo-display');
                if(disp) disp.innerText = rate.toFixed(2) + "x"; // 소수점 2자리로 더 정밀하게
                
                updatePitchDisplay(rate);
            }
        }

        function toggleVinyl(checked) {
            const audio = document.getElementById('audio-engine');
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
                // Vinyl 모드일 때만 키 변화 표시
                // 공식: Semitones = 12 * log2(Rate)
                const semitones = 12 * Math.log2(rate);
                const sign = semitones > 0 ? "+" : "";
                pDisp.innerText = `(${sign}${semitones.toFixed(1)}키)`;
                pDisp.style.visibility = 'visible';
                pDisp.style.color = Math.abs(semitones) > 0.1 ? '#00d2ff' : '#aaa';
            } else {
                pDisp.style.visibility = 'hidden';
            }
        }
        // ── 라이브러리 전체 재구축 ─────────────────────────────────────
        let _rebuildTimer = null;

        function openRebuildModal() {
            document.getElementById('drop-tools').style.display = 'none';
            const modal = document.getElementById('rebuild-modal');
            modal.style.display = 'flex';
            document.getElementById('rebuild-status-text').innerText = '대기 중';
            document.getElementById('rebuild-count').innerText = '0';
            document.getElementById('rebuild-bar').style.width = '0%';
            document.getElementById('rebuild-log').innerText = '';

            // 현재 경로를 기본값으로
            try {
                const disp = document.getElementById('root-display');
                if (disp) document.getElementById('rebuild-path').value = '';
            } catch(e) {}

            // 드라이브 목록 로드
            fetch('/admin/api/explorer/drives').then(r => r.json()).then(drives => {
                const el = document.getElementById('rebuild-drive-list');
                el.style.display = 'flex';
                el.innerHTML = drives.map(d =>
                    `<button onclick="document.getElementById('rebuild-path').value='${d}'"
                        style="padding:4px 12px; background:#333; color:#ff9944; border:1px solid #ff9944;
                               border-radius:4px; cursor:pointer; font-size:0.85rem;">${d}</button>`
                ).join('');
            }).catch(() => {});
        }

        function startRebuild() {
            const path = document.getElementById('rebuild-path').value.trim();
            if (!path) { alert('경로를 입력하세요.'); return; }
            if (!confirm(`[${path}] 의 songs 데이터를 삭제하고 전체 재스캔합니다.\n계속하시겠습니까?`)) return;

            const btn = document.getElementById('btn-rebuild-start');
            btn.disabled = true;
            btn.style.opacity = '0.5';
            btn.innerText = '재구축 중...';
            document.getElementById('rebuild-status-text').innerText = '재구축 중...';
            document.getElementById('rebuild-log').innerText = '';

            fetch('/admin/api/scan/rebuild', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({path: path})
            }).then(r => r.json()).then(data => {
                if (data.status === 'error') {
                    alert(data.msg);
                    _resetRebuildBtn();
                    return;
                }
                if (_rebuildTimer) clearInterval(_rebuildTimer);
                _rebuildTimer = setInterval(_pollRebuild, 1500);
            }).catch(e => {
                alert('오류: ' + e);
                _resetRebuildBtn();
            });
        }

        function _resetRebuildBtn() {
            const btn = document.getElementById('btn-rebuild-start');
            btn.disabled = false;
            btn.style.opacity = '1';
            btn.innerText = '재구축 시작';
        }

        function _pollRebuild() {
            fetch('/admin/api/scan/status').then(r => r.json()).then(m => {
                const added = m.new_added || 0;
                const scanned = m.total_scanned || 0;
                const pct = m.progress_pct || 0;
                const elapsed = m.elapsed_time || '00:00:00';

                document.getElementById('rebuild-count').innerText = added.toLocaleString();
                document.getElementById('rebuild-bar').style.width = pct + '%';
                document.getElementById('rebuild-log').innerText =
                    `스캔: ${scanned.toLocaleString()}곡  추가: ${added.toLocaleString()}곡  경과: ${elapsed}`;

                if (!m.is_running) {
                    clearInterval(_rebuildTimer);
                    _rebuildTimer = null;
                    _resetRebuildBtn();
                    document.getElementById('rebuild-status-text').innerText =
                        `✅ 완료 — ${added.toLocaleString()}곡 등록`;
                    document.getElementById('rebuild-bar').style.width = '100%';
                } else {
                    document.getElementById('rebuild-status-text').innerText =
                        `재구축 중... (${elapsed})`;
                }
            }).catch(() => {});
        }

        // ── 중복 파일 검사 ────────────────────────────────────────────

        // ── 중복 파일 검사 ────────────────────────────────────────────
        let _dupData = {by_file: []};

        function openDupModal() {
            document.getElementById('drop-tools').style.display = 'none';
            document.getElementById('dup-modal').style.display = 'flex';
            document.getElementById('dup-status').innerText = '검사 버튼을 눌러 시작하세요.';
            document.getElementById('dup-results').innerHTML = '';
            const cntEl = document.getElementById('dup-cnt-a');
            if (cntEl) cntEl.innerText = '0';
        }

        function _renderDupResults() {
            const el = document.getElementById('dup-results');
            const data = _dupData.by_file || [];
            if (!data.length) {
                el.innerHTML = '<div style="color:#666; padding:20px; text-align:center;">중복 없음</div>';
                return;
            }
            el.innerHTML = data.map(item => {
                const paths = item.paths.map(p => {
                    const escaped = p.replace(/\\/g, '\\\\').replace(/'/g, "\'");
                    return `<div style="padding:4px 0 4px 12px; color:#aaa; font-family:monospace; font-size:0.78rem;
                                 border-left:2px solid #444; margin:2px 0; cursor:pointer; word-break:break-all;"
                          onclick="addV212('${escaped}')"
                          title="클릭 시 에디터에 추가">📄 ${p}</div>`;
                }).join('');
                return `<div style="margin-bottom:10px; padding:10px; background:#222; border-radius:6px; border-left:3px solid #c084fc;">
                    <div style="color:#f0abfc; font-size:0.85rem; margin-bottom:6px;">
                        <b>${item.key}</b> <span style="color:#666;">(${item.count}개)</span>
                    </div>
                    ${paths}
                </div>`;
            }).join('');
        }

        async function runDupCheck() {
            const btn = document.getElementById('btn-dup-check');
            btn.disabled = true; btn.innerText = '검사 중...';
            document.getElementById('dup-status').innerText = '🔍 file_index 분석 중...';
            document.getElementById('dup-results').innerHTML = '';
            try {
                const res = await fetch('/admin/api/scan/duplicates');
                const d = await res.json();
                if (d.error) {
                    document.getElementById('dup-status').innerText = '오류: ' + d.error;
                    return;
                }
                _dupData = d;
                const cntEl = document.getElementById('dup-cnt-a');
                if (cntEl) cntEl.innerText = d.total_a || 0;
                const total = (d.by_file || []).reduce((s, x) => s + x.count, 0);
                document.getElementById('dup-status').innerText =
                    `${d.total_a || 0}개 그룹 (총 ${total}개 파일) — 경로 클릭 시 에디터에 추가`;
                _renderDupResults();
            } catch(e) {
                document.getElementById('dup-status').innerText = '오류: ' + e;
            } finally {
                btn.disabled = false; btn.innerText = '검사 시작';
            }
        }

