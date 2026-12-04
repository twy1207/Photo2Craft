import { blockKey, boundsBetween, foundationChanges, inBounds, projectBlocks } from './block-grid.js';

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
  const ground = $('export-ground');
  const undo = $('edit-undo');
  const download = $('edit-download');
  const java = $('edit-java');
  const exportStatus = $('export-status');
  const revisions = new Map();
  const materialLabels = { glass: '유리', white_concrete: '흰색 콘크리트', stone_bricks: '석재 벽돌',
    oak_planks: '참나무 판자', deepslate_tiles: '심층암 타일' };
  let data, active = false, show3d = false, exporting = false;
  let original = new Map(), blocks = new Map(), selected = new Set();
  let anchor, drag, outline, bounds, projection, proposal, floorError;

  function revision() { return revisions.get(data?.id); }
  function orthogonal() { return active && !['area', 'single'].includes(mode.value); }
  function slicing() { return orthogonal() && !show3d; }
  function clearSelection() {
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
    const depth = kind.value === 'layer' ? Number(layer.value) : null;
    projection = projectBlocks(blocks, data.size, mode.value, depth);
    const { width, height, axis, pixels, pixel } = projection;
    layer.max = data.size[axis] - 1;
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
    const heightView = mode.value === 'bottom' && depth === null && pixels.size;
    const heights = heightView ? [...pixels.values()].map((hit) => hit.cell[1]) : [];
    const low = heightView ? Math.min(...heights) : 0;
    for (const [index, hit] of pixels) {
      const color = heightView
        ? (proposal ? '#b3c4d0' : 'hsl(' + (182 + 14 * Math.min(8, hit.cell[1] - low)) + ' 47% 55%)')
        : data.colors[hit.cell[3]] || '#f000ff';
      fill(index % width, Math.floor(index / width),
        !proposal && selected.has(hit.key) ? '#e79044' : color);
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
    if (outline) {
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
    apply.disabled = !active || !selected.size || selected.size === blocks.size || Boolean(proposal);
    paint.disabled = !active || !selected.size || Boolean(proposal);
    undo.hidden = !revision()?.steps.length;
    download.hidden = !revision()?.edits.size;
    $('export-ground-control').hidden = !data?.editable;
    java.disabled = download.disabled = exporting || Boolean(proposal);
    kind.hidden = preview3d.hidden = !orthogonal();
    preview3d.setAttribute('aria-pressed', String(show3d));
    preview3d.textContent = show3d ? '방향 편집으로 돌아가기' : '3D에서 확인';
    slice.hidden = !slicing();
    $('slice-controls').hidden = !slicing() || kind.value !== 'layer';
    $('foundation-controls').hidden = !active || (mode.value !== 'bottom' && !proposal);
    floorPreview.disabled = !outline || mode.value !== 'bottom' || !slicing();
    floorApply.hidden = floorCancel.hidden = !proposal;
    floorApply.disabled = !proposal?.changes.size ||
      blocks.size + proposal.filled - proposal.trimmed - proposal.foreground < 1;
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
        layer.value = String(Math.min(Number(layer.value), data.size[projection.axis] - 1));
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
        height <= level || height >= data.size[1]) {
      floorError = '기단 Y보다 높은 본체 확인 Y를 격자 안에서 선택하세요.';
      repaint();
      return;
    }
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

  function commit(changes) {
    if (![...changes].some(([id, name]) => (blocks.get(id)?.[3] ?? null) !== name)) return;
    const edit = revision() ?? { edits: new Map(), steps: [] };
    const previous = new Map();
    for (const [id, name] of changes) {
      if ((blocks.get(id)?.[3] ?? null) === name) continue;
      previous.set(id, edit.edits.get(id));
      if ((original.get(id)?.cell[3] ?? null) === name) edit.edits.delete(id);
      else edit.edits.set(id, name);
    }
    edit.steps.push(previous);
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
    for (const [key, prior] of step) {
      if (prior === undefined) edit.edits.delete(key);
      else edit.edits.set(key, prior);
    }
    proposal = undefined;
    clearSelection();
    refreshBlocks();
    repaint();
  });

  function exportPayload() {
    const payload = { example: data.id, removed: [], materials: [], added: [], ground: ground.checked };
    for (const [id, value] of revision()?.edits ?? []) {
      const item = original.get(id);
      if (!item) payload.added.push(blocks.get(id));
      else if (value === null) payload.removed.push(item.index);
      else payload.materials.push([item.index, value]);
    }
    return payload;
  }

  async function save(kind) {
    if (!data?.editable || exporting || proposal) return;
    const example = data.id;
    exporting = true;
    java.disabled = download.disabled = true;
    exportStatus.hidden = false;
    exportStatus.textContent = '편집본을 저장하는 중입니다.';
    try {
      const response = await fetch('/api/export/' + kind, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(exportPayload()),
      });
      if (!response.ok) throw new Error((await response.json()).error);
      const filename = kind === 'java' ? 'photo2craft-building.zip' : 'blocks-' + example + '-edited.json';
      downloadFile(await response.blob(), filename);
      if (data?.id === example) {
        exportStatus.textContent = kind === 'java'
          ? '월드의 datapacks 폴더에 ZIP을 넣고 /place template photo2craft:building ~ ~ ~ 로 배치합니다.'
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
    if (!event.isPrimary || event.button !== 0 || !slicing()) return;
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
      layer.value = '0';
      kind.value = 'surface';
      ground.checked = false;
      original = new Map();
      if (example) {
        original = new Map(example.scene.blocks.map((row, index) => [
          blockKey(row), { cell: [...row.slice(0, 3), example.scene.palette[row[3]]], index },
        ]));
        material.replaceChildren(...Object.keys(example.colors).map((name) => {
          const short = name.replace('minecraft:', '');
          return new Option(materialLabels[short] ?? short.replaceAll('_', ' '), name);
        }));
        material.value = 'minecraft:glass';
        const max = example.size[1] - 1;
        floorLevel.max = bodyLevel.max = max;
        floorLevel.value = '0';
        bodyLevel.value = String(Math.min(max, Math.max(1, Math.round(example.size[1] * .4))));
        foreground.checked = false;
      }
      refreshBlocks();
      exportStatus.hidden = true;
      update();
    },
    pick(key) {
      if (!active || orthogonal() || !blocks.has(key)) return;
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
    get bounds() { return bounds ?? (anchor && [anchor, anchor]); },
    get selected() { return selected; },
    get blocks() { return blocks; },
    get pending() { return proposal?.changes; },
    get edited() { return Boolean(revision()?.edits.size); },
  };
}
