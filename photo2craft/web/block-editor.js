import { blockKey, boundsBetween, brightnessChanges, foundationChanges, inBounds, projectBlocks } from './block-grid.js';

function downloadFile(content, filename) {
  const url = URL.createObjectURL(content);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function createBlockEditor(onChange) {
  const $ = (id) => document.getElementById(id);
  const panel = $('block-editor');
  const toggle = $('edit-toggle');
  const mode = $('edit-mode');
  const apply = $('edit-apply');
  const paint = $('edit-paint');
  const material = $('edit-material');
  const slice = $('edit-slice');
  const layer = $('slice-layer');
  const kind = $('slice-kind');
  const preview3d = $('edit-preview-3d');
  const sliceContext = slice.getContext('2d');
  const floorLevel = $('foundation-level');
  const bodyLevel = $('foundation-body');
  const foreground = $('foundation-foreground');
  const floorPreview = $('foundation-preview');
  const floorApply = $('foundation-apply');
  const floorCancel = $('foundation-cancel');
  const brightness = $('brightness-controls');
  const brightnessScope = $('brightness-scope');
  const brightnessLevel = $('brightness-level');
  const brightnessApply = $('brightness-apply');
  const brightnessCancel = $('brightness-cancel');
  const brightnessStatus = $('brightness-status');
  const cleanup = $('cleanup-controls');
  const cleanupStrength = $('cleanup-strength');
  const cleanupAnalyze = $('cleanup-preview');
  const cleanupApply = $('cleanup-apply');
  const cleanupCancel = $('cleanup-cancel');
  const cleanupStatus = $('cleanup-status');
  const sizeControls = $('size-controls');
  const sizeExtent = $('size-extent');
  const sizeIncrease = $('size-increase');
  const sizeDecrease = $('size-decrease');
  const sizeAnalyze = $('size-analyze');
  const sizeApply = $('size-apply');
  const sizeCancel = $('size-cancel');
  const sizeStatus = $('size-status');
  const ground = $('export-ground');
  const undo = $('edit-undo');
  const download = $('edit-download');
  const java = $('edit-java');
  const packName = $('pack-name');
  const exportStatus = $('export-status');
  const revisions = new Map();
  const materialLabels = { glass: '유리', white_concrete: '흰색 콘크리트', stone_bricks: '석재 벽돌',
    oak_planks: '참나무 판자', deepslate_tiles: '심층암 타일', oak_leaves: '참나무 잎',
    light_blue_terracotta: '하늘색 테라코타', stone: '돌', polished_andesite: '윤나는 안산암',
    polished_deepslate: '윤나는 심층암', birch_planks: '자작나무 판자', spruce_planks: '가문비나무 판자',
    smooth_stone: '매끄러운 돌', calcite: '방해석', smooth_quartz: '매끄러운 석영 블록',
    deepslate_bricks: '심층암 벽돌', mud_bricks: '진흙 벽돌', terracotta: '테라코타',
    white_terracotta: '흰색 테라코타', light_gray_terracotta: '회백색 테라코타',
    gray_terracotta: '회색 테라코타', red_terracotta: '빨간색 테라코타', brown_terracotta: '갈색 테라코타' };
  let data, active = false, show3d = false, exporting = false;
  let original = new Map(), blocks = new Map(), selected = new Set();
  let anchor, drag, outline, bounds, projection, proposal, floorError, tonePreview;
  let cleanupRequest, cleanupSuggestions, cleanupPreview, cleanupError;
  let sizeRequest, sizePreview, sizeMessage;

  function revision() { return revisions.get(data?.id); }
  function baseResult() { return revision()?.base ?? data; }
  function orthogonal() { return active && !['area', 'single'].includes(mode.value); }
  function slicing() { return orthogonal() && !show3d; }
  function colorPreview() { return tonePreview ?? cleanupPreview; }
  function currentSize() { return baseResult()?.size; }
  function targetExtent() {
    if (!data?.resize_range) return undefined;
    const [min, max] = data.resize_range;
    const value = sizeExtent.valueAsNumber;
    return Number.isInteger(value) && value >= min && value <= max ? value : undefined;
  }
  function clearSize() {
    sizeExtent.value = baseResult()?.extent ?? '';
    sizeRequest?.abort();
    sizeRequest = sizePreview = sizeMessage = undefined;
  }
  function clearBrightness() {
    brightnessLevel.value = '0';
    tonePreview = undefined;
  }
  function clearCleanup() {
    cleanupRequest?.abort();
    cleanupRequest = cleanupPreview = cleanupError = undefined;
  }
  function clearSelection() {
    clearBrightness();
    clearCleanup();
    clearSize();
    anchor = drag = outline = bounds = undefined;
    selected = new Set();
    floorError = '';
  }

  function refreshBlocks() {
    blocks = new Map([...original].map(([id, record]) => [id, record.cell]));
    for (const [id, name] of revision()?.edits ?? []) {
      if (name === null) blocks.delete(id);
      else blocks.set(id, [...id.split(',').map(Number), name]);
    }
  }

  function loadBase() {
    const entry = baseResult();
    original = new Map(entry?.scene.blocks.map((row, index) => [
      blockKey(row), { cell: [...row.slice(0, 3), entry.scene.palette[row[3]]], index },
    ]));
    cleanupSuggestions = undefined;
  }

  function updateBounds() {
    bounds = undefined;
    for (const key of selected) {
      const point = blocks.get(key).slice(0, 3);
      bounds = bounds ? [boundsBetween(bounds[0], point)[0], boundsBetween(bounds[1], point)[1]] : [point, point];
    }
  }

  function selectOnFace(start, end) {
    outline = boundsBetween(start, end);
    const [[x0, y0], [x1, y1]] = outline;
    selected = new Set();
    for (let y = y0; y <= y1; y++) {
      for (let x = x0; x <= x1; x++) {
        const hit = projection.pixels.get(y * projection.width + x);
        if (hit) selected.add(hit.key);
      }
    }
    updateBounds();
  }

  function drawSlice() {
    const displayed = sizePreview ?? { size: currentSize(), blocks };
    let depth = kind.value === 'layer' ? Number(layer.value) : null;
    projection = projectBlocks(displayed.blocks, displayed.size, mode.value, depth);
    layer.max = displayed.size[projection.axis] - 1;
    if (depth !== null && depth > Number(layer.max)) {
      depth = Number(layer.max);
      projection = projectBlocks(displayed.blocks, displayed.size, mode.value, depth);
    }
    const { width, height, axis, pixels, pixel } = projection;
    $('slice-value').value = depth === null ? '' : 'XYZ'[axis] + '=' + projection.layer;
    const cellSize = 14;
    if (slice.width !== width * cellSize || slice.height !== height * cellSize) {
      slice.width = width * cellSize;
      slice.height = height * cellSize;
    }
    const context = sliceContext;
    context.fillStyle = '#f8fafc';
    context.fillRect(0, 0, slice.width, slice.height);
    function fill(x, y, color) {
      context.fillStyle = color;
      context.fillRect(x * cellSize, y * cellSize, cellSize, cellSize);
    }
    const colors = colorPreview();
    const heightView = mode.value === 'bottom' && depth === null && pixels.size && !colors?.size;
    const heights = heightView ? [...pixels.values()].map((hit) => hit.cell[1]) : [];
    const low = heightView ? Math.min(...heights) : 0;
    for (const [index, hit] of pixels) {
      const color = heightView
        ? (proposal ? '#b3c4d0' : 'hsl(' + (182 + 14 * Math.min(8, hit.cell[1] - low)) + ' 47% 55%)')
        : data.colors[colors?.get(hit.key) ?? hit.cell[3]] || '#f000ff';
      fill(index % width, Math.floor(index / width),
        !proposal && !colors?.size && !sizePreview && selected.has(hit.key) ? '#e79044' : color);
    }
    if (proposal) {
      const preview = new Map();
      for (const [key, name] of proposal.changes) {
        const point = key.split(',').map(Number);
        if (depth === null || point[axis] === projection.layer) {
          const [x, y] = pixel(point);
          const index = y * width + x;
          preview.set(index, (preview.get(index) ?? 0) | (name === null ? 1 : 2));
        }
      }
      for (const [index, changes] of preview) {
        const x = index % width, y = Math.floor(index / width);
        fill(x, y, changes === 1 ? '#e58d65' : '#67c8b0');
        if (changes === 3) {
          context.fillStyle = '#e58d65';
          context.fillRect(x * cellSize, y * cellSize, cellSize / 2, cellSize);
        }
      }
    }
    context.beginPath();
    for (let x = 0; x <= width; x++) {
      context.moveTo(x * cellSize + .5, 0);
      context.lineTo(x * cellSize + .5, slice.height);
    }
    for (let y = 0; y <= height; y++) {
      context.moveTo(0, y * cellSize + .5);
      context.lineTo(slice.width, y * cellSize + .5);
    }
    context.strokeStyle = '#52718446';
    context.stroke();
    if (outline && !sizePreview) {
      const [[x0, y0], [x1, y1]] = outline;
      context.strokeStyle = '#be561e';
      context.lineWidth = 2;
      context.strokeRect(x0 * cellSize + 1, y0 * cellSize + 1,
        (x1 - x0 + 1) * cellSize - 2, (y1 - y0 + 1) * cellSize - 2);
      context.lineWidth = 1;
    }
  }

  function update() {
    panel.hidden = !data?.editable;
    toggle.setAttribute('aria-pressed', String(active));
    toggle.textContent = active ? '편집 닫기' : '블록 편집';
    $('edit-options').hidden = !active;
    const cleaning = Boolean(cleanupRequest || cleanupPreview?.size);
    const resizing = Boolean(sizeRequest || sizePreview);
    const previewing = Boolean(proposal || tonePreview?.size || cleaning || resizing);
    apply.disabled = !active || !selected.size || selected.size === blocks.size || previewing;
    paint.disabled = !active || !selected.size || previewing;
    undo.hidden = !revision()?.steps.length;
    download.hidden = !revision()?.edits.size && !revision()?.base;
    $('export-ground-control').hidden = !data?.editable;
    java.disabled = download.disabled = exporting || previewing;
    kind.hidden = preview3d.hidden = !orthogonal();
    preview3d.setAttribute('aria-pressed', String(show3d));
    preview3d.textContent = show3d ? '방향 편집으로 돌아가기' : '3D에서 확인';
    slice.hidden = !slicing();
    $('slice-controls').hidden = !slicing() || kind.value !== 'layer';
    $('foundation-controls').hidden = !active || (mode.value !== 'bottom' && !proposal);
    if (data) floorLevel.max = bodyLevel.max = currentSize()[1] - 1;
    floorPreview.disabled = !outline || mode.value !== 'bottom' || !slicing()
      || currentSize()[1] < 2 || Boolean(tonePreview?.size || cleaning || resizing);
    floorApply.hidden = floorCancel.hidden = !proposal;
    floorApply.disabled = !proposal?.changes.size ||
      blocks.size + proposal.filled - proposal.trimmed - proposal.foreground < 1;
    brightness.hidden = !data?.brightness?.length;
    const noSelection = brightnessScope.value === 'selection' && !selected.size;
    brightnessScope.disabled = Boolean(proposal || resizing) || cleaning;
    brightnessLevel.disabled = brightnessScope.disabled || noSelection || !blocks.size;
    brightnessApply.disabled = !tonePreview?.size;
    const level = brightnessLevel.valueAsNumber;
    const levelLabel = level === 0 ? '기본 밝기' : `${level < 0 ? '어둡게' : '밝게'} ${Math.abs(level)}단계`;
    brightnessLevel.setAttribute('aria-valuetext', levelLabel);
    brightnessCancel.disabled = level === 0;
    brightnessStatus.value = noSelection ? '먼저 밝기를 조절할 블록을 선택하세요.'
      : tonePreview?.size ? `${levelLabel} · ${tonePreview.size.toLocaleString('ko-KR')}개 교체 예정`
      : level === 0 ? levelLabel : `${levelLabel} · 이 방향으로 바꿀 수 있는 재질이 없습니다.`;
    cleanup.hidden = !baseResult()?.color_cleanup;
    cleanupStrength.disabled = Boolean(proposal || tonePreview?.size || cleanupRequest || resizing);
    cleanupAnalyze.disabled = cleanupStrength.disabled;
    cleanupApply.disabled = !cleanupPreview?.size;
    cleanupCancel.disabled = !cleanupRequest && !cleanupPreview;
    cleanupStatus.value = cleanupError ?? (cleanupRequest ? 'GLB 표면을 확인하는 중…'
      : cleanupPreview?.size ? `${cleanupPreview.size.toLocaleString('ko-KR')}개 교체 예정`
      : cleanupPreview ? '이 강도에서 추가로 통합할 얼룩이 없습니다.' : '');
    const [min, max] = data?.resize_range ?? [];
    sizeControls.hidden = min === undefined;
    sizeExtent.min = min ?? '';
    sizeExtent.max = max ?? '';
    sizeExtent.disabled = sizeControls.hidden || Boolean(proposal || colorPreview()?.size || cleanupRequest || sizeRequest);
    const size = currentSize();
    const currentExtent = baseResult()?.extent;
    const target = targetExtent();
    const stepFrom = target ?? currentExtent;
    sizeIncrease.disabled = sizeExtent.disabled || stepFrom >= max;
    sizeDecrease.disabled = sizeExtent.disabled || stepFrom <= min;
    sizeAnalyze.disabled = sizeExtent.disabled || target === undefined || target === currentExtent || Boolean(sizePreview);
    sizeApply.disabled = !sizePreview;
    sizeCancel.disabled = !sizeRequest && !sizePreview && target === currentExtent;
    sizeStatus.value = sizeControls.hidden ? ''
      : sizeRequest ? '원본 GLB를 새 크기로 변환하고 보정하는 중…'
      : sizePreview ? `${sizePreview.size.join(' × ')}블록 · GLB 보정 미리보기${revision()?.edits.size
        ? ' · 적용하면 기존 편집은 되돌리기에서 복원할 수 있습니다.' : ''}`
      : sizeMessage ?? (target === undefined ? `${min}~${max} 사이의 정수를 입력하세요.`
      : target !== currentExtent ? '새 크기 미리보기를 누르면 원본 GLB부터 다시 보정합니다.'
      : `${size.join(' × ')}블록`);
    if (slicing()) drawSlice();

    let message = revision()?.edits.size ? '편집한 블록 ' + revision().edits.size.toLocaleString('ko-KR') + '개'
      : '방향을 고르고 편집할 위치를 선택하세요.';
    if (slicing()) message = mode.value === 'bottom' ? '겉면의 색은 바닥 높이입니다. 기단이나 전경 범위를 드래그하세요.'
      : '겉면 또는 단면에서 편집할 블록을 드래그하세요.';
    if (active && mode.value === 'single') message = '편집할 블록 하나를 클릭하세요.';
    if (active && mode.value === 'area') message = anchor ? '두 번째 모서리 블록을 클릭하세요.' : '첫 번째 모서리 블록을 클릭하세요.';
    if (selected.size) message = selected.size.toLocaleString('ko-KR') + '개 선택';
    if (bounds) message += ' · (' + bounds[0].join(', ') + ')–(' + bounds[1].join(', ') + ')';
    if (proposal) {
      message = 'Y=' + proposal.level + ' · 기단 ' + proposal.supported + '열 · 청록색 채움 ' +
        proposal.filled + ' · 주황색 제거 ' + (proposal.trimmed + proposal.foreground);
    }
    $('edit-status').textContent = floorError || message;
  }

  function repaint() {
    update();
    onChange();
  }

  toggle.addEventListener('click', () => {
    active = !active;
    show3d = false;
    proposal = undefined;
    clearSelection();
    repaint();
  });
  mode.addEventListener('change', () => {
    show3d = false;
    clearSelection();
    layer.value = '0';
    repaint();
  });
  preview3d.addEventListener('click', () => {
    show3d = !show3d;
    repaint();
  });
  for (const control of [kind, layer]) {
    control.addEventListener('input', () => {
      clearSelection();
      if (!kind.hidden && kind.value === 'layer' && control === kind && projection) {
        // Keep the slider within the selected direction on every change.
        layer.value = String(Math.min(Number(layer.value), currentSize()[projection.axis] - 1));
      }
      repaint();
    });
  }
  for (const control of [floorLevel, bodyLevel, foreground]) {
    control.addEventListener('input', () => {
      proposal = undefined;
      floorError = '';
      repaint();
    });
  }
  floorPreview.addEventListener('click', () => {
    const level = floorLevel.valueAsNumber;
    const height = bodyLevel.valueAsNumber;
    if (!Number.isInteger(level) || !Number.isInteger(height) || level < 0 ||
        height <= level || height >= currentSize()[1]) {
      floorError = '기단 Y보다 높은 본체 확인 Y를 격자 안에서 선택하세요.';
      repaint();
      return;
    }
    clearBrightness();
    floorError = '';
    proposal = foundationChanges(blocks, outline, level, height, foreground.checked);
    if (!proposal.changes.size) floorError = '이 범위에서 채우거나 제거할 기단 블록이 없습니다.';
    if (blocks.size + proposal.filled - proposal.trimmed - proposal.foreground < 1) {
      floorError = '최소 한 블록을 남겨 주세요.';
    }
    repaint();
  });
  floorCancel.addEventListener('click', () => {
    proposal = undefined;
    floorError = '';
    repaint();
  });
  floorApply.addEventListener('click', () => {
    const changes = proposal?.changes;
    if (changes?.size) commit(changes);
  });

  function previewBrightness() {
    const level = brightnessLevel.valueAsNumber;
    const keys = brightnessScope.value === 'selection' ? selected : blocks.keys();
    tonePreview = level && !proposal ? brightnessChanges(blocks, keys, data.brightness, level) : undefined;
    repaint();
  }

  brightnessScope.addEventListener('change', previewBrightness);
  brightnessLevel.addEventListener('input', previewBrightness);
  brightnessApply.addEventListener('click', () => {
    if (tonePreview?.size) commit(tonePreview);
  });
  brightnessCancel.addEventListener('click', () => {
    clearBrightness();
    repaint();
  });

  function previewCleanup() {
    clearBrightness();
    const edits = revision()?.edits;
    const scene = baseResult().scene;
    cleanupPreview = new Map();
    for (const [index, material] of cleanupSuggestions[cleanupStrength.value]) {
      const key = blockKey(scene.blocks[index]);
      if (!edits?.has(key)) cleanupPreview.set(key, material);
    }
    repaint();
  }

  cleanupAnalyze.addEventListener('click', async () => {
    if (cleanupAnalyze.disabled) return;
    cleanupError = undefined;
    if (cleanupSuggestions) {
      previewCleanup();
      return;
    }
    const request = new AbortController();
    cleanupRequest = request;
    repaint();
    try {
      const response = await fetch('/api/color-cleanup', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ example: baseResult().id }), signal: request.signal,
      });
      const result = await response.json();
      if (cleanupRequest !== request) return;
      if (!response.ok) throw new Error(result.error);
      cleanupSuggestions = result;
    } catch (error) {
      if (cleanupRequest !== request) return;
      cleanupError = error.message || '색 통합 결과를 불러오지 못했습니다.';
    }
    cleanupRequest = undefined;
    if (cleanupSuggestions) previewCleanup();
    else repaint();
  });
  cleanupStrength.addEventListener('change', () => {
    if (cleanupPreview) previewCleanup();
  });
  cleanupApply.addEventListener('click', () => {
    if (cleanupPreview?.size) commit(cleanupPreview);
  });
  cleanupCancel.addEventListener('click', () => {
    clearCleanup();
    repaint();
  });

  function changeTargetSize() {
    sizeRequest?.abort();
    sizeRequest = sizePreview = sizeMessage = undefined;
    repaint();
  }

  function stepSize(change) {
    const extent = targetExtent() ?? baseResult().extent;
    sizeExtent.value = String(extent + change);
    changeTargetSize();
  }

  sizeExtent.addEventListener('input', changeTargetSize);
  sizeIncrease.addEventListener('click', () => stepSize(1));
  sizeDecrease.addEventListener('click', () => stepSize(-1));
  sizeAnalyze.addEventListener('click', async () => {
    if (sizeAnalyze.disabled) return;
    const request = new AbortController();
    const payload = { example: baseResult().id, extent: targetExtent() };
    sizeRequest = request;
    sizeMessage = undefined;
    repaint();
    try {
      const response = await fetch('/api/resize', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload), signal: request.signal,
      });
      const entry = await response.json();
      if (sizeRequest !== request) return;
      if (!response.ok) throw new Error(entry.error);
      const { scene, size } = entry;
      const preview = new Map(scene.blocks.map((row) => [
        blockKey(row), [...row.slice(0, 3), scene.palette[row[3]]],
      ]));
      sizePreview = { entry, size, blocks: preview };
    } catch (error) {
      if (sizeRequest !== request) return;
      sizeMessage = error.message || '새 크기로 변환하지 못했습니다.';
    }
    sizeRequest = undefined;
    repaint();
  });
  sizeApply.addEventListener('click', () => {
    if (!sizePreview) return;
    const edit = revision() ?? { edits: new Map(), steps: [] };
    const hadEdits = edit.edits.size > 0;
    edit.steps.push({ base: edit.base, edits: edit.edits });
    edit.base = sizePreview.entry;
    edit.edits = new Map();
    revisions.set(data.id, edit);
    clearSelection();
    loadBase();
    refreshBlocks();
    sizeMessage = `${currentSize().join(' × ')}블록 · 보정 적용 완료${hadEdits ? ' · 되돌리면 이전 편집이 복원됩니다.' : ''}`;
    repaint();
  });
  sizeCancel.addEventListener('click', () => {
    clearSize();
    repaint();
  });

  function commit(changes) {
    if (!changes.size) return;
    const edit = revision() ?? { edits: new Map(), steps: [] };
    const previous = new Map();
    for (const [id, name] of changes) {
      if ((blocks.get(id)?.[3] ?? null) === name) continue;
      previous.set(id, edit.edits.get(id));
      if ((original.get(id)?.cell[3] ?? null) === name) edit.edits.delete(id);
      else edit.edits.set(id, name);
    }
    if (!previous.size) return;
    edit.steps.push({ previous });
    revisions.set(data.id, edit);
    proposal = undefined;
    clearSelection();
    refreshBlocks();
    repaint();
  }

  apply.addEventListener('click', () => {
    if (!apply.disabled) commit(new Map([...selected].map((key) => [key, null])));
  });
  paint.addEventListener('click', () => {
    if (!paint.disabled) commit(new Map([...selected].map((key) => [key, material.value])));
  });
  undo.addEventListener('click', () => {
    const edit = revision();
    const step = edit?.steps.pop();
    if (!step) return;
    if (step.previous) {
      for (const [key, prior] of step.previous) {
        if (prior === undefined) edit.edits.delete(key);
        else edit.edits.set(key, prior);
      }
    } else {
      edit.base = step.base;
      edit.edits = step.edits;
      loadBase();
    }
    proposal = undefined;
    clearSelection();
    refreshBlocks();
    repaint();
  });

  function exportPayload() {
    const payload = { example: baseResult().id, removed: [], materials: [], added: [], ground: ground.checked };
    for (const [id, value] of revision()?.edits ?? []) {
      const item = original.get(id);
      if (!item) payload.added.push(blocks.get(id));
      else if (value === null) payload.removed.push(item.index);
      else payload.materials.push([item.index, value]);
    }
    return payload;
  }

  async function save(kind) {
    if (!data?.editable || exporting || proposal || colorPreview()?.size || cleanupRequest || sizeRequest || sizePreview) return;
    const payload = exportPayload();
    if (kind === 'java') {
      packName.value = packName.value.trim();
      if (!packName.reportValidity()) return;
      payload.name = packName.value;
    }
    const example = data.id;
    exporting = true;
    java.disabled = download.disabled = true;
    exportStatus.hidden = false;
    exportStatus.textContent = '편집본을 저장하는 중입니다.';
    try {
      const response = await fetch('/api/export/' + kind, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!response.ok) throw new Error((await response.json()).error);
      const filename = kind === 'java' ? `photo2craft-${payload.name}.zip` : 'blocks-' + payload.example + '-edited.json';
      downloadFile(await response.blob(), filename);
      if (data?.id === example) {
        exportStatus.textContent = kind === 'java'
          ? `월드의 datapacks 폴더에 ZIP을 넣고 /place template photo2craft:${payload.name} ~ ~ ~ 로 배치합니다.`
          : '편집한 블록 JSON을 저장했습니다.';
      }
    } catch (error) {
      if (data?.id === example) exportStatus.textContent = error.message || '편집본을 저장하지 못했습니다.';
    } finally {
      exporting = false;
      update();
    }
  }

  download.addEventListener('click', () => save('blocks'));
  java.addEventListener('click', () => save('java'));

  function slicePoint(event, clamp = false) {
    const rect = slice.getBoundingClientRect();
    const { width, height } = projection;
    const size = Math.min(rect.width / width, rect.height / height);
    if (!size) return;
    let x = Math.floor((event.clientX - rect.left - (rect.width - width * size) / 2) / size);
    let y = Math.floor((event.clientY - rect.top - (rect.height - height * size) / 2) / size);
    if (clamp) {
      x = Math.max(0, Math.min(width - 1, x));
      y = Math.max(0, Math.min(height - 1, y));
    }
    if (x < 0 || x >= width || y < 0 || y >= height) return;
    return [x, y];
  }

  slice.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary || event.button !== 0 || !slicing() || sizeRequest || sizePreview) return;
    const first = slicePoint(event);
    if (!first) return;
    proposal = undefined;
    clearSelection();
    drag = { id: event.pointerId, first, last: first };
    slice.setPointerCapture(event.pointerId);
    selectOnFace(first, first);
    repaint();
  });

  function updateDrag(event) {
    if (drag?.id !== event.pointerId) return;
    const end = slicePoint(event, true);
    if (!end || end.every((value, i) => value === drag.last[i])) return;
    drag.last = end;
    selectOnFace(drag.first, end);
    repaint();
  }
  slice.addEventListener('pointermove', updateDrag);
  slice.addEventListener('pointerup', (event) => {
    updateDrag(event);
    drag = undefined;
  });
  slice.addEventListener('pointercancel', () => {
    clearSelection();
    repaint();
  });

  return {
    open(example) {
      data = example;
      active = show3d = false;
      proposal = undefined;
      clearSelection();
      loadBase();
      cleanupStrength.value = 'normal';
      brightnessScope.value = 'all';
      layer.value = '0';
      kind.value = 'surface';
      ground.checked = false;
      if (example) {
        material.replaceChildren(...Object.keys(example.colors).map((name) => {
          const short = name.replace('minecraft:', '');
          return new Option(materialLabels[short] ?? short.replaceAll('_', ' '), name);
        }));
        material.value = 'minecraft:glass';
        const max = currentSize()[1] - 1;
        floorLevel.max = bodyLevel.max = max;
        floorLevel.value = '0';
        bodyLevel.value = String(Math.min(max, Math.max(1, Math.round(currentSize()[1] * .4))));
        foreground.checked = false;
      }
      refreshBlocks();
      exportStatus.hidden = true;
      update();
    },
    pick(key) {
      if (!active || orthogonal() || sizeRequest || sizePreview || !blocks.has(key)) return;
      clearBrightness();
      clearCleanup();
      const point = blocks.get(key).slice(0, 3);
      if (mode.value === 'area' && !anchor) {
        clearSelection();
        anchor = point;
      } else {
        bounds = boundsBetween(anchor ?? point, point);
        selected = new Set([...blocks].filter(([, cell]) => inBounds(cell.slice(0,3), bounds)).map(([id]) => id));
        anchor = undefined;
      }
      repaint();
    },
    cancelSelection() {
      if (!active) return;
      proposal = undefined;
      clearSelection();
      repaint();
    },
    get active() { return active; },
    get slicing() { return slicing(); },
    get bounds() { return sizePreview ? undefined : (bounds ?? (anchor && [anchor, anchor])); },
    get selected() { return sizePreview ? new Set() : selected; },
    get size() { return sizePreview?.size ?? currentSize(); },
    get displayBlocks() { return sizePreview?.blocks ?? blocks; },
    get pending() { return proposal?.changes; },
    get colorPreview() { return colorPreview(); },
    get result() { return sizePreview?.entry ?? baseResult(); },
    get edited() { return Boolean(revision()?.edits.size || revision()?.base); },
  };
}
