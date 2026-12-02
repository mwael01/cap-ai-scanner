import assert from "node:assert/strict";
import { test } from "node:test";
import { cameraGeometry, rotateGrid, rotatePoint } from "../edge_node/static/camera-view.js";

test("native images and A4 guides fit every rotation without stretching or cropping", () => {
  for (const [width, height] of [
    [1920, 1080],
    [2592, 1944],
    [1654, 2339],
  ]) {
    for (const rotation of [0, 90, 180, 270]) {
      const g = cameraGeometry(width, height, rotation);
      const turned = rotation === 90 || rotation === 270;
      const viewWidth = turned ? height : width;
      const viewHeight = turned ? width : height;
      assert.equal(g.aspect, viewWidth / viewHeight);
      const imageWidth = (g.imageWidth / 100) * viewWidth;
      const imageHeight = (g.imageHeight / 100) * viewHeight;
      assert.ok(Math.abs(imageWidth / imageHeight - width / height) < 1e-9);
      assert.ok(
        Math.abs((turned ? imageHeight : imageWidth) - viewWidth) < 1e-9,
      );
      assert.ok(
        Math.abs((turned ? imageWidth : imageHeight) - viewHeight) < 1e-9,
      );
      assert.ok(g.guideWidth <= 94.000001 && g.guideHeight <= 94.000001);
      const guideAspect =
        (g.guideWidth * viewWidth) / (g.guideHeight * viewHeight);
      assert.ok(Math.abs(guideAspect - 210 / 297) < 1e-9);
    }
  }
});

test("lighting cells follow the viewed frame without changing saved sensor values", () => {
  const grid = [
    [1, 2, 3],
    [4, 5, 6],
    [7, 8, 9],
  ];
  assert.deepEqual(rotateGrid(grid, 90), [
    [7, 4, 1],
    [8, 5, 2],
    [9, 6, 3],
  ]);
  assert.deepEqual(rotateGrid(grid, 180), [
    [9, 8, 7],
    [6, 5, 4],
    [3, 2, 1],
  ]);
  assert.deepEqual(rotateGrid(grid, 270), [
    [3, 6, 9],
    [2, 5, 8],
    [1, 4, 7],
  ]);
  assert.deepEqual(grid, [
    [1, 2, 3],
    [4, 5, 6],
    [7, 8, 9],
  ]);
  assert.deepEqual(rotateGrid([], 90), []);
});

test("native marker coordinates rotate with the camera preview", () => {
  const point = [0.125, 0.25];
  assert.deepEqual(rotatePoint(point, 0), [0.125, 0.25]);
  assert.deepEqual(rotatePoint(point, 90), [0.75, 0.125]);
  assert.deepEqual(rotatePoint(point, 180), [0.875, 0.75]);
  assert.deepEqual(rotatePoint(point, 270), [0.25, 0.875]);
});
