"use strict";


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
            "[data-theme-option]"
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

        let activeIndex = -1;

        themeOptions.forEach((option, index) => {

            const isActive =
                option.dataset.themeOption === themeMode;

            if (isActive) {
                activeIndex = index;
            }

            option.setAttribute(
                "aria-pressed",
                String(isActive)
            );

            option.classList.toggle(
                "is-active",
                isActive
            );

        });

        if (themeSwitch && activeIndex >= 0) {

            themeSwitch.style.setProperty(
                "--theme-thumb-x",
                `${activeIndex * 30}px`
            );

        }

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
