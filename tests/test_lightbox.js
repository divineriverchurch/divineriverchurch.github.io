"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const gallery = require("../src/assets/js/main.js");

const photos = Array.from({ length: 11 }, (_, index) => ({
    id: `photo-${index + 1}`,
    src: `/assets/images/thanksgiving/photo-${index + 1}.webp`,
    alt: `Photo ${index + 1}`,
    caption: `Caption ${index + 1}`,
    width: 1080,
    height: 1080
}));

test("tapped photo id resolves to its exact gallery index", () => {
    assert.equal(
        gallery.findThanksgivingPhotoIndex(photos, "photo-1"),
        0
    );
    assert.equal(
        gallery.findThanksgivingPhotoIndex(photos, "photo-7"),
        6
    );
    assert.equal(
        gallery.findThanksgivingPhotoIndex(photos, "photo-11"),
        10
    );
    assert.equal(
        gallery.findThanksgivingPhotoIndex(photos, "missing"),
        -1
    );
    assert.equal(
        gallery.getThanksgivingPhoto(photos, "photo-2"),
        photos[1]
    );
    assert.equal(
        gallery.getThanksgivingPhoto(photos, "missing"),
        null
    );
    assert.equal(
        gallery.findThanksgivingPhotoIndex(null, "photo-1"),
        -1
    );
});

test("single 11-photo sequence wraps first and last positions", () => {
    assert.equal(gallery.getThanksgivingWrapIndex(0, 11), 0);
    assert.equal(gallery.getThanksgivingWrapIndex(10, 11), 10);
    assert.equal(gallery.getThanksgivingWrapIndex(11, 11), 0);
    assert.equal(gallery.getThanksgivingWrapIndex(-1, 11), 10);
    assert.equal(gallery.getThanksgivingWrapIndex(12, 11), 1);
    assert.equal(gallery.getThanksgivingWrapIndex(0, 0), -1);
    assert.equal(gallery.getThanksgivingWrapIndex(0, -1), -1);
    assert.equal(gallery.getThanksgivingWrapIndex(0, 2.5), -1);

    assert.equal(
        gallery.getThanksgivingPositionLabel(0, 11),
        "1 of 11"
    );
    assert.equal(
        gallery.getThanksgivingPositionLabel(10, 11),
        "11 of 11"
    );
    assert.equal(
        gallery.getThanksgivingPositionLabel(-1, 11),
        "11 of 11"
    );
    assert.equal(gallery.getThanksgivingPositionLabel(0, 0), "");
});

test("keyboard keys map to previous next and close", () => {
    assert.equal(
        gallery.getThanksgivingKeyAction("ArrowLeft"),
        "previous"
    );
    assert.equal(
        gallery.getThanksgivingKeyAction("ArrowRight"),
        "next"
    );
    assert.equal(gallery.getThanksgivingKeyAction("Escape"), "close");
    assert.equal(gallery.getThanksgivingKeyAction("Esc"), "close");
    assert.equal(gallery.getThanksgivingKeyAction("Tab"), null);
    assert.equal(gallery.getThanksgivingKeyAction("Enter"), null);
    assert.equal(gallery.getThanksgivingKeyAction("a"), null);
});

test("horizontal swipes navigate while vertical and short gestures do not", () => {
    assert.equal(
        gallery.getThanksgivingSwipeAction(-90, 10),
        "next"
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(90, -10),
        "previous"
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(-49, 0),
        null
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(49, 0),
        null
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(-45, 80),
        null
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(-80, 80),
        null
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(Number.NaN, 0),
        null
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(-70, Number.NaN),
        null
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(-70, 0, 25),
        "next"
    );
    assert.equal(
        gallery.getThanksgivingSwipeAction(30, 0, 25),
        "previous"
    );
});
