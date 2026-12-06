const VIEWS = {
  front: [2, 0, 0, 1, false, true],
  back: [2, 1, 0, 1, true, true],
  left: [0, 0, 2, 1, true, true],
  right: [0, 1, 2, 1, false, true],
  top: [1, 1, 0, 2, false, false],
  bottom: [1, 0, 0, 2, false, false],
};

export const blockKey = (cell) => cell.slice(0, 3).join(',');

export function boundsBetween(first, last) {
  return [
    first.map((value, axis) => Math.min(value, last[axis])),
    first.map((value, axis) => Math.max(value, last[axis])),
  ];
}

export function inBounds(point, [minimum, maximum]) {
  return point.every((value, axis) => minimum[axis] <= value && value <= maximum[axis]);
}

export function projectBlocks(blocks, size, view, depth = null) {
  const [axis, side, u, v, flipU, flipV] = VIEWS[view];
  const width = size[u], height = size[v];
  const layer = depth === null ? null : side ? size[axis] - 1 - depth : depth;
  const pixels = new Map();
  function pixel(cell) {
    return [flipU ? width - 1 - cell[u] : cell[u], flipV ? height - 1 - cell[v] : cell[v]];
  }
  for (const [key, cell] of blocks) {
    if (layer !== null && cell[axis] !== layer) continue;
    const [x, y] = pixel(cell);
    const index = y * width + x;
    const previous = pixels.get(index);
    if (!previous || (side ? cell[axis] > previous.cell[axis] : cell[axis] < previous.cell[axis])) {
      pixels.set(index, { key, cell });
    }
  }
  return { width, height, axis, layer, pixels, pixel };
}

export function foundationChanges(blocks, area, level, bodyHeight, includeLowForeground = false) {
  const columns = new Map();
  const maxFill = 3;
  for (const [key, cell] of blocks) {
    const [x, y, z] = cell;
    if (!inBounds([x, z], area)) continue;
    const column = x + ',' + z;
    if (!columns.has(column)) columns.set(column, []);
    columns.get(column).push([key, cell]);
  }

  const changes = new Map();
  let supported = 0, filled = 0, trimmed = 0, foreground = 0;
  for (const column of columns.values()) {
    const [x, , z] = column[0][1];
    let firstAbove, bottom = Infinity, top = -1;
    for (const [, cell] of column) {
      const y = cell[1];
      bottom = Math.min(bottom, y);
      top = Math.max(top, y);
      if (y >= level && (!firstAbove || y < firstAbove[1])) firstAbove = cell;
    }
    if (top >= bodyHeight && bottom <= level + maxFill && firstAbove && firstAbove[1] <= level + maxFill) {
      supported++;
      for (const [key, cell] of column) {
        if (cell[1] >= level) continue;
        changes.set(key, null);
        trimmed++;
      }
      for (let y = level; y < firstAbove[1]; y++) {
        changes.set(blockKey([x, y, z]), firstAbove[3]);
        filled++;
      }
    } else if (includeLowForeground) {
      const lowForeground = top < bodyHeight && top <= level + 2 * maxFill;
      for (const [key, cell] of column) {
        if (lowForeground || cell[1] < level) {
          changes.set(key, null);
          foreground++;
        }
      }
    }
  }
  return { changes, supported, filled, trimmed, foreground, level };
}
export function brightnessChanges(blocks, keys, groups, level) {
  const alternatives = new Map();
  for (const group of groups) {
    group.forEach((material, index) => {
      const adjusted = Math.max(0, Math.min(group.length - 1, index + level));
      if (adjusted !== index) alternatives.set(material, group[adjusted]);
    });
  }
  const changes = new Map();
  for (const key of keys) {
    const material = alternatives.get(blocks.get(key)?.[3]);
    if (material) changes.set(key, material);
  }
  return changes;
}
