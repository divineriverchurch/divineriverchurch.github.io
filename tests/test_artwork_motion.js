"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const artwork = require("../src/assets/js/main.js");

const {
    BIBLE_ARTWORK_STATES,
    reduceBibleArtworkState,
    getBibleArtworkPlaybackPolicy
} = artwork;

const base = {
    hasUserPaused: false,
    webMAvailable: true,
    posterAvailable: true
};


test("reduced motion keeps the static fallback and hides controls", () => {
    const policy = getBibleArtworkPlaybackPolicy(
        base,
        {
            reducedMotion: true,
            isOffScreen: false,
            isHidden: false
        }
    );

    assert.equal(policy.state, BIBLE_ARTWORK_STATES.STATIC);
    assert.equal(policy.shouldPlay, false);
    assert.equal(policy.showControls, false);
});


test("saveData and slow connections stay static", () => {
    const cases = [
        { saveData: true },
        { effectiveType: "2g" },
        { effectiveType: "slow-2g" }
    ];

    for (const conditions of cases) {
        const policy = getBibleArtworkPlaybackPolicy(
            base,
            conditions
        );

        assert.equal(policy.state, BIBLE_ARTWORK_STATES.STATIC);
        assert.equal(policy.shouldPlay, false);
        assert.equal(policy.showControls, false);
    }
});


test("off-screen and hidden tabs pause but keep controls", () => {
    const cases = [
        { isOffScreen: true },
        { isHidden: true }
    ];

    for (const conditions of cases) {
        const policy = getBibleArtworkPlaybackPolicy(
            base,
            conditions
        );

        assert.equal(policy.state, BIBLE_ARTWORK_STATES.PAUSED);
        assert.equal(policy.shouldPlay, false);
        assert.equal(policy.showControls, true);
    }
});


test("manual pause persists until explicit manual play", () => {
    let state = reduceBibleArtworkState(
        base,
        { type: "manual-pause" }
    );

    let policy = getBibleArtworkPlaybackPolicy(
        state,
        {
            isOffScreen: false,
            isHidden: false
        }
    );

    assert.equal(policy.state, BIBLE_ARTWORK_STATES.PAUSED);
    assert.equal(policy.reason, "manual-pause");

    /*
     * Still paused after returning on-screen and visible.
     */
    policy = getBibleArtworkPlaybackPolicy(
        state,
        {
            isOffScreen: false,
            isHidden: false
        }
    );

    assert.equal(policy.state, BIBLE_ARTWORK_STATES.PAUSED);
    assert.equal(policy.shouldPlay, false);

    /*
     * Explicit manual play resumes.
     */
    state = reduceBibleArtworkState(
        state,
        { type: "manual-play" }
    );

    policy = getBibleArtworkPlaybackPolicy(
        state,
        {
            isOffScreen: false,
            isHidden: false
        }
    );

    assert.equal(policy.state, BIBLE_ARTWORK_STATES.PLAYING);
    assert.equal(policy.shouldPlay, true);
});


test("WebM or poster errors fall back to static without controls", () => {
    const webmState = reduceBibleArtworkState(
        base,
        { type: "webm-error" }
    );

    const webmPolicy = getBibleArtworkPlaybackPolicy(
        webmState,
        {
            isOffScreen: false,
            isHidden: false
        }
    );

    assert.equal(webmPolicy.state, BIBLE_ARTWORK_STATES.STATIC);
    assert.equal(webmPolicy.showControls, false);


    const posterState = reduceBibleArtworkState(
        base,
        { type: "poster-error" }
    );

    const posterPolicy = getBibleArtworkPlaybackPolicy(
        posterState,
        {
            isOffScreen: false,
            isHidden: false
        }
    );

    assert.equal(posterPolicy.state, BIBLE_ARTWORK_STATES.STATIC);
    assert.equal(posterPolicy.showControls, false);
});


test("autoplay is the default when every condition allows it", () => {
    const policy = getBibleArtworkPlaybackPolicy(
        base,
        {
            isOffScreen: false,
            isHidden: false
        }
    );

    assert.equal(policy.state, BIBLE_ARTWORK_STATES.PLAYING);
    assert.equal(policy.shouldPlay, true);
    assert.equal(policy.showControls, true);
});