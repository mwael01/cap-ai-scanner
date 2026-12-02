/* Native pixels stay untouched; every camera view uses this display geometry. */
export function cameraGeometry(width, height, rotation = 0) {
  const quarterTurn = rotation === 90 || rotation === 270;
  const displayWidth = quarterTurn ? height : width;
  const displayHeight = quarterTurn ? width : height;
  const guideWidth = Math.min(displayWidth, (displayHeight * 210) / 297) * 0.94;
  return {
    aspect: displayWidth / displayHeight,
    imageWidth: (width / displayWidth) * 100,
    imageHeight: (height / displayHeight) * 100,
    guideWidth: (guideWidth / displayWidth) * 100,
    guideHeight: ((guideWidth * 297) / 210 / displayHeight) * 100,
  };
}

export function orientImage(image, rotation, width, height) {
  const frame = image.parentElement;
  const geometry = cameraGeometry(
    image.naturalWidth || width,
    image.naturalHeight || height,
    rotation,
  );
  frame.style.aspectRatio = String(geometry.aspect);
  frame.dataset.rotation = String(rotation);
  image.style.width = `${geometry.imageWidth}%`;
  image.style.height = `${geometry.imageHeight}%`;
  image.style.setProperty("--preview-rotation", `${rotation}deg`);
  return geometry;
}

export function rotatePoint([x, y], rotation) {
  for (let turns = 0; turns < rotation / 90; turns++) [x, y] = [1 - y, x];
  return [x, y];
}

export function rotateGrid(grid, rotation) {
  if (!grid.length) return [];
  let result = grid.map((row) => [...row]);
  for (let turns = 0; turns < rotation / 90; turns++)
    result = result[0].map((_, x) => result.map((row) => row[x]).reverse());
  return result;
}
