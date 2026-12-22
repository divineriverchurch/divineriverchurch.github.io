"use strict";


// ========================================================
// PURE PROGRAMME VISIBILITY HELPERS
//
// Kept outside the DOM bootstrap so the Kampala calendar
// boundaries can be verified directly with Node.
// ========================================================

const KAMPALA_TIME_ZONE = "Africa/Kampala";
const MAX_TIMEOUT_MS = 2147483647;


function parseHHMM(value) {

    const [hours, minutes] = String(value || "00:00")
        .split(":")
        .map(Number);

    return (hours * 3600) + (minutes * 60);

}


function getZonedParts(date, timeZone = KAMPALA_TIME_ZONE) {

    const formatter = new Intl.DateTimeFormat(
        "en-GB",
        {
            timeZone,
            year: "numeric",
            month: "2-digit",
            day: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hourCycle: "h23"
        }
    );

    const parts = {};

    formatter
        .formatToParts(date)
        .forEach((part) => {

            if (part.type !== "literal") {
                parts[part.type] = part.value;
            }

        });

    return {
        year: Number(parts.year),
        month: Number(parts.month),
        day: Number(parts.day),
        hour: Number(parts.hour),
        minute: Number(parts.minute),
        second: Number(parts.second)
    };

}


function calendarWeekdayIndex(parts) {

    return new Date(
        Date.UTC(parts.year, parts.month - 1, parts.day)
    ).getUTCDay();

}


function daysInMonth(year, month) {

    return new Date(Date.UTC(year, month, 0)).getUTCDate();

}


function shiftDateParts(parts, days) {

    const shifted = new Date(
        Date.UTC(parts.year, parts.month - 1, parts.day + days)
    );

    return {
        year: shifted.getUTCFullYear(),
        month: shifted.getUTCMonth() + 1,
        day: shifted.getUTCDate()
    };

}


function datePartsKey(parts) {

    return [
        String(parts.year).padStart(4, "0"),
        String(parts.month).padStart(2, "0"),
        String(parts.day).padStart(2, "0")
    ].join("-");

}


function isOccurrenceDate(parts, config) {

    const weekday = calendarWeekdayIndex(parts);

    if (config.recurrenceKind === "weekly") {
        return weekday === config.targetWeekdayIndex;
    }

    if (config.recurrenceKind === "monthly_last_weekday") {
        return (
            weekday === config.targetWeekdayIndex &&
            parts.day + 7 > daysInMonth(parts.year, parts.month)
        );
    }

    return false;

}


function normalizeVisibilityConfig(config) {

    return {
        recurrenceKind: config.recurrenceKind,
        targetWeekdayIndex: Number(config.targetWeekdayIndex),
        timeZone: config.timeZone || KAMPALA_TIME_ZONE,
        visibleFrom: config.visibleFrom || "00:00",
        visibleUntilNextDay: config.visibleUntilNextDay || "00:00",
        exceptions: Array.isArray(config.exceptions)
            ? config.exceptions
            : []
    };

}


function isProgrammeVisible(now, rawConfig) {

    const config = normalizeVisibilityConfig(rawConfig);
    const parts = getZonedParts(now, config.timeZone);
    const from = parseHHMM(config.visibleFrom);
    const until = parseHHMM(config.visibleUntilNextDay);
    const nowSeconds =
        (parts.hour * 3600) +
        (parts.minute * 60) +
        parts.second;

    let anchor = null;

    if (from === until) {

        anchor = nowSeconds >= from
            ? parts
            : shiftDateParts(parts, -1);

    } else if (until > from) {

        if (nowSeconds < from || nowSeconds >= until) {
            return false;
        }

        anchor = parts;

    } else if (nowSeconds >= from) {

        anchor = parts;

    } else if (nowSeconds < until) {

        anchor = shiftDateParts(parts, -1);

    } else {

        return false;

    }

    if (!isOccurrenceDate(anchor, config)) {
        return false;
    }

    return !config.exceptions.includes(datePartsKey(anchor));

}


function millisecondsUntilNextMidnight(now, timeZone = KAMPALA_TIME_ZONE) {

    const parts = getZonedParts(now, timeZone);
    const secondsOfDay =
        (parts.hour * 3600) +
        (parts.minute * 60) +
        parts.second;

    return Math.max(
        0,
        ((86400 - secondsOfDay) * 1000) - now.getMilliseconds()
    );

}


const programmeVisibilityApi = {
    parseHHMM,
    getZonedParts,
    isProgrammeVisible,
    millisecondsUntilNextMidnight
};


if (typeof module !== "undefined" && module.exports) {
    module.exports = programmeVisibilityApi;
}


if (typeof document !== "undefined") {

document.addEventListener("DOMContentLoaded", () => {

    // ========================================================
    // MOBILE NAVIGATION
    // ========================================================

    const navToggle = document.querySelector(
        "[data-nav-toggle]"
    );

    const navigation = document.querySelector(
        "[data-navigation]"
    );

    const siteHeader = document.querySelector(
        "[data-site-header]"
    );


    function setNavigationState(open) {

        if (!navToggle || !navigation) {
            return;
        }

        navigation.dataset.open = String(open);

        if (siteHeader) {
            siteHeader.dataset.navOpen = String(open);
        }

        navToggle.setAttribute(
            "aria-expanded",
            String(open)
        );

        const label = navToggle.querySelector(
            ".visually-hidden"
        );

        if (label) {

            label.textContent = open
                ? "Close navigation"
                : "Open navigation";

        }

    }


    if (navToggle && navigation) {

        navToggle.addEventListener(
            "click",
            () => {

                const isOpen =
                    navigation.dataset.open === "true";

                setNavigationState(
                    !isOpen
                );

            }
        );


        navigation
            .querySelectorAll("a")
            .forEach((link) => {

                link.addEventListener(
                    "click",
                    () => {

                        setNavigationState(
                            false
                        );

                    }
                );

            });


        document.addEventListener(
            "keydown",
            (event) => {

                if (
                    event.key === "Escape" &&
                    navigation.dataset.open === "true"
                ) {

                    setNavigationState(
                        false
                    );

                    navToggle.focus();

                }

            }
        );


        const desktopQuery = window.matchMedia(
            "(min-width: 1024px)"
        );


        desktopQuery.addEventListener(
            "change",
            (event) => {

                if (event.matches) {

                    setNavigationState(
                        false
                    );

                }

            }
        );

    }



    // ========================================================
    // THEME - SYSTEM / LIGHT / DARK
    // ========================================================

    const themeOptions = Array.from(
        document.querySelectorAll(
            "[data-theme-choice], [data-theme-option]"
        )
    );

    const themeSwitch = document.querySelector(
        "[data-theme-switcher]"
    );

    const systemThemeQuery = window.matchMedia(
        "(prefers-color-scheme: dark)"
    );

    const validThemeModes = [
        "system",
        "light",
        "dark"
    ];

    let themeMode = readStoredThemeMode();


    function readStoredThemeMode() {

        try {

            const storedMode =
                localStorage.getItem("drc-theme");

            if (validThemeModes.includes(storedMode)) {
                return storedMode;
            }

        } catch (error) {

            // Fall back to system mode.

        }

        return "system";

    }


    function resolveThemeMode(mode) {

        if (mode === "system") {
            return systemThemeQuery.matches
                ? "dark"
                : "light";
        }

        return mode;

    }


    function updateThemeSwitcher() {

        if (themeSwitch) {
            themeSwitch.dataset.themeMode = themeMode;
        }

        themeOptions.forEach((option) => {

            const optionMode =
                option.dataset.themeChoice ||
                option.dataset.themeOption;

            const isActive =
                optionMode === themeMode;

            option.setAttribute(
                "aria-pressed",
                String(isActive)
            );

            option.classList.toggle(
                "is-active",
                isActive
            );

        });

    }


    function applyThemeMode(
        mode,
        persist = true
    ) {

        if (!validThemeModes.includes(mode)) {
            return;
        }

        themeMode = mode;

        const resolvedTheme = resolveThemeMode(mode);

        document.documentElement.dataset.theme =
            resolvedTheme;

        document.documentElement.dataset.themeMode =
            mode;


        if (persist) {

            try {

                localStorage.setItem(
                    "drc-theme",
                    mode
                );

            } catch (error) {

                // Theme still works for the current page.

            }

        }

        updateThemeSwitcher();

    }


    applyThemeMode(themeMode, false);


    themeOptions.forEach((option) => {

        option.addEventListener(
            "click",
            () => {

                applyThemeMode(
                    option.dataset.themeChoice ||
                    option.dataset.themeOption
                );

            }
        );

    });


    systemThemeQuery.addEventListener(
        "change",
        () => {

            if (themeMode === "system") {

                applyThemeMode(
                    "system",
                    false
                );

            }

        }
    );



    // ========================================================
    // GIVE PAGE - CENTENARY BANK FLIP CARD
    // ========================================================

    const giveFlipCards = Array.from(
        document.querySelectorAll(
            "[data-give-flip-card]"
        )
    );


    giveFlipCards.forEach((card) => {

        const frontFace = card.querySelector(
            "[data-give-card-front]"
        );

        const backFace = card.querySelector(
            "[data-give-card-back]"
        );

        const openButton = card.querySelector(
            "[data-give-flip-open]"
        );

        const routes = Array.from(
            card.querySelectorAll(
                "[data-give-route]"
            )
        );

        const routeButtons = Array.from(
            card.querySelectorAll(
                "[data-give-route-target]"
            )
        );

        const backToAccountButtons =
            Array.from(
                card.querySelectorAll(
                    "[data-give-back-account]"
                )
            );


        if (
            !frontFace ||
            !backFace ||
            !openButton ||
            !routes.length
        ) {
            return;
        }


        const firstRoute =
            routes[0];

        const firstRouteId =
            firstRoute.dataset.giveRoute;


        // ----------------------------------------------------
        // Face Accessibility State
        // ----------------------------------------------------

        function setFaceState(flipped) {

            frontFace.setAttribute(
                "aria-hidden",
                String(flipped)
            );

            backFace.setAttribute(
                "aria-hidden",
                String(!flipped)
            );


            if ("inert" in frontFace) {

                frontFace.inert =
                    flipped;

                backFace.inert =
                    !flipped;

            } else {

                if (flipped) {

                    frontFace.setAttribute(
                        "inert",
                        ""
                    );

                    backFace.removeAttribute(
                        "inert"
                    );

                } else {

                    backFace.setAttribute(
                        "inert",
                        ""
                    );

                    frontFace.removeAttribute(
                        "inert"
                    );

                }

            }

        }


        // ----------------------------------------------------
        // Show One Transfer Route
        // ----------------------------------------------------

        function showRoute(
            routeId,
            moveFocus = false
        ) {

            let activeRoute = null;


            routes.forEach((route) => {

                const isActive =
                    route.dataset.giveRoute ===
                    routeId;


                route.hidden =
                    !isActive;

                route.classList.toggle(
                    "is-active",
                    isActive
                );


                if (isActive) {

                    activeRoute =
                        route;


                    const scrollArea =
                        route.querySelector(
                            ".give-transfer-route__instructions-scroll"
                        );


                    if (scrollArea) {

                        scrollArea.scrollTop =
                            0;

                    }

                }

            });


            if (
                moveFocus &&
                activeRoute
            ) {

                activeRoute.focus();

            }

        }


        // ----------------------------------------------------
        // Reset Card Route
        // ----------------------------------------------------

        function resetGiveCardRoute() {

            showRoute(
                firstRouteId,
                false
            );

        }


        // ----------------------------------------------------
        // Open Transfer Options
        // ----------------------------------------------------

        function openTransferOptions() {

            resetGiveCardRoute();

            card.classList.add(
                "is-flipped"
            );

            setFaceState(
                true
            );


            window.requestAnimationFrame(
                () => {

                    firstRoute.focus();

                }
            );

        }


        // ----------------------------------------------------
        // Return to Account
        // ----------------------------------------------------

        function returnToAccount() {

            card.classList.remove(
                "is-flipped"
            );

            setFaceState(
                false
            );

            resetGiveCardRoute();


            window.requestAnimationFrame(
                () => {

                    openButton.focus();

                }
            );

        }


        // ----------------------------------------------------
        // Initial State
        // ----------------------------------------------------

        card.classList.remove(
            "is-flipped"
        );

        setFaceState(
            false
        );

        resetGiveCardRoute();


        // ----------------------------------------------------
        // View Transfer Options
        // ----------------------------------------------------

        openButton.addEventListener(
            "click",
            () => {

                openTransferOptions();

            }
        );


        // ----------------------------------------------------
        // Transfer Route Navigation
        // ----------------------------------------------------

        routeButtons.forEach(
            (button) => {

                button.addEventListener(
                    "click",
                    () => {

                        const targetRouteId =
                            button.dataset
                                .giveRouteTarget;


                        if (!targetRouteId) {
                            return;
                        }


                        const targetExists =
                            routes.some(
                                (route) =>
                                    route.dataset.giveRoute ===
                                    targetRouteId
                            );


                        if (!targetExists) {
                            return;
                        }


                        showRoute(
                            targetRouteId,
                            true
                        );

                    }
                );

            }
        );


        // ----------------------------------------------------
        // Back to Account
        // ----------------------------------------------------

        backToAccountButtons.forEach(
            (button) => {

                button.addEventListener(
                    "click",
                    () => {

                        returnToAccount();

                    }
                );

            }
        );


        // ----------------------------------------------------
        // Escape Key
        // ----------------------------------------------------

        document.addEventListener(
            "keydown",
            (event) => {

                if (
                    event.key !== "Escape" ||
                    !card.classList.contains(
                        "is-flipped"
                    )
                ) {
                    return;
                }


                returnToAccount();

            }
        );

    });



    // ========================================================
    // SERMONS GALLERY - MEDIA CARDS
    // ========================================================

    const sermonCards = Array.from(
        document.querySelectorAll(
            "[data-sermon-card]"
        )
    );


    // --------------------------------------------------------
    // Reset Sermon Card
    // --------------------------------------------------------

    function resetSermonCard(card) {

        const cardTrigger = card.querySelector(
            "[data-sermon-card-trigger]"
        );

        const options = card.querySelector(
            "[data-sermon-card-options]"
        );

        const audioTrigger = card.querySelector(
            "[data-sermon-audio-trigger]"
        );

        const audioArea = card.querySelector(
            "[data-sermon-audio]"
        );

        const audioPlayer =
            audioArea
                ? audioArea.querySelector(
                    "audio"
                )
                : null;


        if (audioPlayer) {

            audioPlayer.pause();

        }


        if (audioArea) {

            audioArea.hidden =
                true;

        }


        if (audioTrigger) {

            audioTrigger.setAttribute(
                "aria-expanded",
                "false"
            );

            audioTrigger.textContent =
                "Listen";

        }


        if (options) {

            options.hidden =
                true;

        }


        if (cardTrigger) {

            cardTrigger.setAttribute(
                "aria-expanded",
                "false"
            );

        }


        card.classList.remove(
            "is-open",
            "is-audio-open"
        );

    }


    // --------------------------------------------------------
    // Find Open Sermon Card
    // --------------------------------------------------------

    function getOpenSermonCard() {

        return (
            sermonCards.find(
                (card) =>
                    card.classList.contains(
                        "is-open"
                    )
            ) || null
        );

    }


    // --------------------------------------------------------
    // Initialise Sermon Cards
    // --------------------------------------------------------

    sermonCards.forEach((card) => {

        const cardTrigger = card.querySelector(
            "[data-sermon-card-trigger]"
        );

        const options = card.querySelector(
            "[data-sermon-card-options]"
        );

        const audioTrigger = card.querySelector(
            "[data-sermon-audio-trigger]"
        );

        const audioArea = card.querySelector(
            "[data-sermon-audio]"
        );

        const audioPlayer =
            audioArea
                ? audioArea.querySelector(
                    "audio"
                )
                : null;


        // ----------------------------------------------------
        // View Options
        // ----------------------------------------------------

        if (
            cardTrigger &&
            options
        ) {

            cardTrigger.addEventListener(
                "click",
                () => {

                    const isOpen =
                        card.classList.contains(
                            "is-open"
                        );


                    if (isOpen) {

                        resetSermonCard(
                            card
                        );

                        return;

                    }


                    /*
                     * Opening a sermon closes any other
                     * currently open sermon.
                     */
                    sermonCards.forEach(
                        (otherCard) => {

                            if (
                                otherCard !== card
                            ) {

                                resetSermonCard(
                                    otherCard
                                );

                            }

                        }
                    );


                    options.hidden =
                        false;

                    cardTrigger.setAttribute(
                        "aria-expanded",
                        "true"
                    );

                    card.classList.add(
                        "is-open"
                    );

                }
            );

        }


        // ----------------------------------------------------
        // Optional Future Audio
        // ----------------------------------------------------

        if (
            audioTrigger &&
            audioArea &&
            audioPlayer
        ) {

            audioTrigger.addEventListener(
                "click",
                async () => {

                    const isAudioOpen =
                        card.classList.contains(
                            "is-audio-open"
                        );


                    if (isAudioOpen) {

                        audioPlayer.pause();

                        audioArea.hidden =
                            true;

                        card.classList.remove(
                            "is-audio-open"
                        );

                        audioTrigger.setAttribute(
                            "aria-expanded",
                            "false"
                        );

                        audioTrigger.textContent =
                            "Listen";

                        return;

                    }


                    audioArea.hidden =
                        false;

                    card.classList.add(
                        "is-audio-open"
                    );

                    audioTrigger.setAttribute(
                        "aria-expanded",
                        "true"
                    );

                    audioTrigger.textContent =
                        "Hide Audio";


                    try {

                        await audioPlayer.play();

                    } catch (error) {

                        console.warn(
                            "Audio playback could not start automatically.",
                            error
                        );

                    }

                }
            );

        }

    });



    // ========================================================
    // SERMON CARD - CLICK OUTSIDE
    // ========================================================

    document.addEventListener(
        "click",
        (event) => {

            const openCard =
                getOpenSermonCard();


            if (!openCard) {
                return;
            }


            /*
             * Clicking anywhere inside the currently open
             * sermon card should leave it open.
             */
            if (
                openCard.contains(
                    event.target
                )
            ) {
                return;
            }


            /*
             * Load More is deliberately excluded here.
             *
             * If a sermon card is open and the visitor
             * selects Load More, the open sermon should
             * remain open while the next sermons appear.
             */
            const loadMoreControl =
                event.target.closest(
                    "[data-sermons-load-more]"
                );


            if (loadMoreControl) {
                return;
            }


            resetSermonCard(
                openCard
            );

        }
    );



    // ========================================================
    // SERMON CARD - ESCAPE
    // ========================================================

    document.addEventListener(
        "keydown",
        (event) => {

            if (
                event.key !== "Escape"
            ) {
                return;
            }


            const openCard =
                getOpenSermonCard();


            if (!openCard) {
                return;
            }


            resetSermonCard(
                openCard
            );

        }
    );



    // ========================================================
    // SERMON CARD - VIEWPORT VISIBILITY
    // ========================================================

    if (
        "IntersectionObserver" in window
    ) {

        const sermonVisibilityObserver =
            new IntersectionObserver(
                (entries) => {

                    entries.forEach(
                        (entry) => {

                            const card =
                                entry.target;


                            if (
                                !card.classList.contains(
                                    "is-open"
                                )
                            ) {
                                return;
                            }


                            /*
                             * Keep the card open while any
                             * part of it remains visible.
                             */
                            if (
                                entry.isIntersecting
                            ) {
                                return;
                            }


                            /*
                             * Card has fully left the
                             * viewport.
                             */
                            resetSermonCard(
                                card
                            );

                        }
                    );

                },
                {
                    threshold: 0
                }
            );


        sermonCards.forEach(
            (card) => {

                sermonVisibilityObserver.observe(
                    card
                );

            }
        );

    }



    // ========================================================
    // SERMONS GALLERY - LOAD MORE
    // ========================================================

    const sermonsGallery =
        document.querySelector(
            "[data-sermons-gallery]"
        );


    if (sermonsGallery) {

        const galleryItems = Array.from(
            sermonsGallery.querySelectorAll(
                "[data-sermons-gallery-item]"
            )
        );

        const loadMoreButton =
            sermonsGallery.querySelector(
                "[data-sermons-load-more]"
            );


        /*
         * Read the page size defined in sermons.html.
         *
         * Current value:
         *
         * data-sermons-page-size="12"
         *
         * If it is missing or invalid, use 12.
         */
        const configuredPageSize =
            Number.parseInt(
                sermonsGallery.dataset
                    .sermonsPageSize,
                10
            );


        const pageSize =
            Number.isInteger(
                configuredPageSize
            ) &&
            configuredPageSize > 0
                ? configuredPageSize
                : 12;


        /*
         * Initial gallery:
         *
         * 12 sermons maximum.
         */
        let visibleCount =
            Math.min(
                pageSize,
                galleryItems.length
            );


        // ----------------------------------------------------
        // Apply Gallery Visibility
        // ----------------------------------------------------

        function updateSermonGalleryVisibility() {

            galleryItems.forEach(
                (item, index) => {

                    item.hidden =
                        index >= visibleCount;

                }
            );


            /*
             * Hide the Load More control once every
             * sermon has been revealed.
             */
            if (loadMoreButton) {

                const allVisible =
                    visibleCount >=
                    galleryItems.length;


                loadMoreButton.hidden =
                    allVisible;

                loadMoreButton.disabled =
                    allVisible;

            }

        }


        /*
         * Establish initial state:
         *
         * Sermons 1-12 visible.
         * Sermons 13+ hidden.
         */
        updateSermonGalleryVisibility();


        // ----------------------------------------------------
        // Load More
        // ----------------------------------------------------

        if (loadMoreButton) {

            loadMoreButton.addEventListener(
                "click",
                () => {

                    /*
                     * Reveal another group of 12.
                     *
                     * 56 sermons:
                     *
                     * Initial  1-12
                     * Click 1  13-24
                     * Click 2  25-36
                     * Click 3  37-48
                     * Click 4  49-56
                     *
                     * The button then disappears.
                     */
                    visibleCount =
                        Math.min(
                            visibleCount +
                            pageSize,
                            galleryItems.length
                        );


                    updateSermonGalleryVisibility();

                }
            );

        }

    }




    // ========================================================
    // EVENTS - ACCESSIBLE EXPAND / COLLAPSE
    // ========================================================

    const eventDetails = Array.from(
        document.querySelectorAll(
            "[data-event-details]"
        )
    );

    const eventCarousel =
        document.querySelector(
            "[data-event-carousel]"
        );

    const reducedMotionQuery =
        window.matchMedia(
            "(prefers-reduced-motion: reduce)"
        );


    if (eventDetails.length) {

        const syncEventExpandedState =
            (details) => {

                const summary =
                    details.querySelector(
                        "summary"
                    );

                if (summary) {

                    summary.setAttribute(
                        "aria-expanded",
                        details.open
                            ? "true"
                            : "false"
                    );

                }

            };


        eventDetails.forEach(
            (details) => {

                const summary =
                    details.querySelector(
                        "summary"
                    );

                const closeButton =
                    details.querySelector(
                        "[data-event-close]"
                    );


                syncEventExpandedState(
                    details
                );


                details.addEventListener(
                    "toggle",
                    () => {

                        syncEventExpandedState(
                            details
                        );


                        if (!details.open) {
                            return;
                        }


                        eventDetails.forEach(
                            (otherDetails) => {

                                if (
                                    otherDetails !== details
                                    && otherDetails.open
                                ) {

                                    otherDetails.open =
                                        false;

                                    syncEventExpandedState(
                                        otherDetails
                                    );

                                }

                            }
                        );


                        if (eventCarousel) {

                            eventCarousel.dataset.paused =
                                "true";

                        }

                    }
                );


                if (summary) {

                    summary.addEventListener(
                        "keydown",
                        (event) => {

                            if (
                                event.key !== "Enter"
                                && event.key !== " "
                                && event.key !== "Spacebar"
                            ) {
                                return;
                            }


                            event.preventDefault();

                            details.open =
                                !details.open;

                            syncEventExpandedState(
                                details
                            );

                        }
                    );

                }


                if (closeButton) {

                    closeButton.addEventListener(
                        "click",
                        () => {

                            const card =
                                details.closest(
                                    ".event-card"
                                );

                            details.open =
                                false;

                            syncEventExpandedState(
                                details
                            );


                            if (summary) {

                                summary.focus({
                                    preventScroll: true
                                });

                            }


                            if (card) {

                                card.scrollIntoView({
                                    behavior:
                                        reducedMotionQuery.matches
                                            ? "auto"
                                            : "smooth",
                                    block: "start"
                                });

                            }

                        }
                    );

                }

            }
        );


        document.addEventListener(
            "keydown",
            (event) => {

                if (event.key !== "Escape") {
                    return;
                }


                const openDetails =
                    eventDetails.find(
                        (details) => details.open
                    );


                if (!openDetails) {
                    return;
                }


                event.preventDefault();

                openDetails.open =
                    false;

                syncEventExpandedState(
                    openDetails
                );


                const summary =
                    openDetails.querySelector(
                        "summary"
                    );


                if (summary) {

                    summary.focus({
                        preventScroll: true
                    });

                }

            }
        );

    }


    // ========================================================
    // EVENTS - PREVIOUS EVENTS CAROUSEL
    // ========================================================

    if (eventCarousel) {

        const track =
            eventCarousel.querySelector(
                "[data-event-carousel-track]"
            );

        const previousButton =
            eventCarousel.querySelector(
                "[data-event-carousel-prev]"
            );

        const nextButton =
            eventCarousel.querySelector(
                "[data-event-carousel-next]"
            );


        if (track) {

            const carouselStep = () => {

                const firstCard =
                    track.querySelector(
                        ".event-card"
                    );

                const styles =
                    window.getComputedStyle(
                        track
                    );

                const gap =
                    Number.parseFloat(
                        styles.columnGap
                    ) || 0;


                return firstCard
                    ? firstCard.getBoundingClientRect().width
                        + gap
                    : track.clientWidth;

            };


            const updateCarouselControls = () => {

                const maxScroll =
                    track.scrollWidth
                    - track.clientWidth;


                if (previousButton) {

                    previousButton.disabled =
                        track.scrollLeft <= 1;

                }


                if (nextButton) {

                    nextButton.disabled =
                        track.scrollLeft
                        >= maxScroll - 1;

                }

            };


            const moveCarousel = (direction) => {

                eventCarousel.dataset.paused =
                    "true";


                track.scrollBy({
                    left:
                        carouselStep()
                        * direction,
                    behavior:
                        reducedMotionQuery.matches
                            ? "auto"
                            : "smooth"
                });

            };


            if (previousButton) {

                previousButton.addEventListener(
                    "click",
                    () => moveCarousel(-1)
                );

            }


            if (nextButton) {

                nextButton.addEventListener(
                    "click",
                    () => moveCarousel(1)
                );

            }


            track.addEventListener(
                "scroll",
                updateCarouselControls,
                {
                    passive: true
                }
            );


            window.addEventListener(
                "resize",
                updateCarouselControls
            );


            updateCarouselControls();

        }

    }


    // ========================================================
    // HOME UI POLISH - PROGRESS, BACK TO TOP, SCROLL REVEAL
    // ========================================================

    const reducedMotionPreference = window.matchMedia(
        "(prefers-reduced-motion: reduce)"
    );

    const progressBar = document.querySelector(
        "[data-reading-progress]"
    );

    if (progressBar) {

        let progressTicking = false;

        const updateReadingProgress = () => {

            const scrollableHeight =
                document.documentElement.scrollHeight
                - window.innerHeight;

            const ratio = scrollableHeight > 0
                ? Math.min(
                    1,
                    Math.max(
                        0,
                        window.scrollY / scrollableHeight
                    )
                )
                : 0;

            progressBar.style.transform =
                `scaleX(${ratio})`;

            progressTicking = false;

        };

        const requestProgressUpdate = () => {

            if (!progressTicking) {

                progressTicking = true;

                window.requestAnimationFrame(
                    updateReadingProgress
                );

            }

        };

        updateReadingProgress();

        window.addEventListener(
            "scroll",
            requestProgressUpdate,
            {
                passive: true
            }
        );

        window.addEventListener(
            "resize",
            requestProgressUpdate
        );

    }


    const backToTop = document.querySelector(
        "[data-back-to-top]"
    );

    if (backToTop) {

        const hero = document.querySelector(
            ".home-hero"
        );

        let backToTopTicking = false;

        const updateBackToTop = () => {

            const heroThreshold = hero
                ? hero.offsetTop + hero.offsetHeight * 0.6
                : 480;

            const threshold = Math.max(
                200,
                heroThreshold
            );

            backToTop.hidden =
                window.scrollY <= threshold;

            backToTopTicking = false;

        };

        const requestBackToTopUpdate = () => {

            if (!backToTopTicking) {

                backToTopTicking = true;

                window.requestAnimationFrame(
                    updateBackToTop
                );

            }

        };

        updateBackToTop();

        window.addEventListener(
            "scroll",
            requestBackToTopUpdate,
            {
                passive: true
            }
        );

        window.addEventListener(
            "resize",
            requestBackToTopUpdate
        );

        backToTop.addEventListener(
            "click",
            (event) => {

                event.preventDefault();

                window.scrollTo({
                    top: 0,
                    behavior: reducedMotionPreference.matches
                        ? "auto"
                        : "smooth"
                });

            }
        );

    }


    if (
        !reducedMotionPreference.matches
        && "IntersectionObserver" in window
    ) {

        const revealTargets = Array.from(
            document.querySelectorAll(
                "main > section:not(.home-hero)"
            )
        );

        if (revealTargets.length) {

            const revealObserver = new IntersectionObserver(
                (entries, observer) => {

                    entries.forEach((entry) => {

                        if (entry.isIntersecting) {

                            entry.target.classList.add(
                                "is-visible"
                            );

                            observer.unobserve(
                                entry.target
                            );

                        }

                    });

                },
                {
                    threshold: 0.12,
                    rootMargin: "0px 0px -40px 0px"
                }
            );

            revealTargets.forEach((target) => {

                target.classList.add("reveal");

                revealObserver.observe(target);

            });

            reducedMotionPreference.addEventListener(
                "change",
                (event) => {

                    if (event.matches) {

                        revealObserver.disconnect();

                        revealTargets.forEach((target) => {

                            target.classList.add(
                                "is-visible"
                            );

                        });

                    }

                }
            );

        }

    }


    // ========================================================
    // OVERNIGHT PRAYER DAY-OF VISIBILITY
    // ========================================================

    const visibilityCards = Array.from(
        document.querySelectorAll(
            "[data-programme-visibility]"
        )
    );

    if (visibilityCards.length) {

        const visibilityEntries = visibilityCards.map(
            (card) => {

                let exceptions = [];

                try {
                    exceptions = JSON.parse(
                        card.dataset.exceptions || "[]"
                    );
                } catch (error) {
                    exceptions = [];
                }

                return {
                    card,
                    config: {
                        recurrenceKind: card.dataset.recurrenceKind,
                        targetWeekdayIndex: Number(
                            card.dataset.targetWeekday
                        ),
                        timeZone: card.dataset.timezone,
                        visibleFrom: card.dataset.visibleFrom,
                        visibleUntilNextDay:
                            card.dataset.visibleUntilNextDay,
                        exceptions
                    }
                };

            }
        );

        const programmeDays = Array.from(
            document.querySelectorAll("[data-programme-day]")
        );

        let visibilityTimer = null;


        function applyProgrammeVisibility(now = new Date()) {

            visibilityEntries.forEach(
                ({ card, config }) => {

                    const visible = isProgrammeVisible(
                        now,
                        config
                    );

                    card.hidden = !visible;
                    card.dataset.visibleToday = String(visible);

                }
            );

            programmeDays.forEach((day) => {

                if (
                    !day.querySelector(
                        "[data-programme-visibility]"
                    )
                ) {
                    return;
                }

                const hasVisibleCard = Array.from(
                    day.querySelectorAll(".programme-card")
                ).some((card) => !card.hidden);

                day.hidden = !hasVisibleCard;

            });

        }


        function scheduleProgrammeVisibility() {

            if (visibilityTimer !== null) {
                window.clearTimeout(visibilityTimer);
            }

            const delay = Math.min(
                millisecondsUntilNextMidnight(new Date()),
                MAX_TIMEOUT_MS
            );

            visibilityTimer = window.setTimeout(
                () => {

                    applyProgrammeVisibility();
                    scheduleProgrammeVisibility();

                },
                delay + 250
            );

        }


        applyProgrammeVisibility();
        scheduleProgrammeVisibility();


        document.addEventListener(
            "visibilitychange",
            () => {

                if (!document.hidden) {
                    applyProgrammeVisibility();
                    scheduleProgrammeVisibility();
                }

            }
        );

    }


    // ========================================================
    // FLOATING NAVBAR - SCROLL STATE
    // ========================================================

    const floatingHeader = document.querySelector(
        "[data-site-header]"
    );

    if (floatingHeader) {

        let headerTicking = false;

        const updateHeaderScrollState = () => {

            floatingHeader.dataset.scrolled = String(
                window.scrollY > 8
            );

            headerTicking = false;

        };

        const requestHeaderUpdate = () => {

            if (!headerTicking) {

                headerTicking = true;

                window.requestAnimationFrame(
                    updateHeaderScrollState
                );

            }

        };

        updateHeaderScrollState();

        window.addEventListener(
            "scroll",
            requestHeaderUpdate,
            {
                passive: true
            }
        );

        window.addEventListener(
            "resize",
            requestHeaderUpdate
        );

    }


}); // End DOMContentLoaded

} // End document guard
