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


const KAMPALA_OFFSET_MS = 3 * 3600 * 1000;
const COUNTDOWN_WEEKDAYS = {
    sunday: 0,
    monday: 1,
    tuesday: 2,
    wednesday: 3,
    thursday: 4,
    friday: 5,
    saturday: 6
};
const COUNTDOWN_WEEKDAY_NAMES = [
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday"
];
const COUNTDOWN_MONTH_NAMES = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December"
];


function parseCountdownDateKey(value) {

    if (typeof value !== "string") {
        return null;
    }

    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());

    if (!match) {
        return null;
    }

    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    const check = new Date(Date.UTC(year, month - 1, day));

    if (
        check.getUTCFullYear() !== year ||
        check.getUTCMonth() + 1 !== month ||
        check.getUTCDate() !== day
    ) {
        return null;
    }

    return { year, month, day };

}


function countdownLocalMs(parts, time, dayOffset = 0) {

    const hhmm = String(time || "").split(":").map(Number);

    if (hhmm.length !== 2 || hhmm.some(Number.isNaN)) {
        return null;
    }

    return (
        Date.UTC(
            parts.year,
            parts.month - 1,
            parts.day + dayOffset,
            hhmm[0],
            hhmm[1]
        ) - KAMPALA_OFFSET_MS
    );

}


function countdownDateKeyFromMs(ms) {

    const shifted = new Date(ms + KAMPALA_OFFSET_MS);

    return [
        String(shifted.getUTCFullYear()).padStart(4, "0"),
        String(shifted.getUTCMonth() + 1).padStart(2, "0"),
        String(shifted.getUTCDate()).padStart(2, "0")
    ].join("-");

}


function countdownWeekdayFromParts(parts) {

    return new Date(
        Date.UTC(parts.year, parts.month - 1, parts.day)
    ).getUTCDay();

}


function countdownWeekdayIndex(value) {

    if (typeof value !== "string") {
        return -1;
    }

    const key = value.trim().toLowerCase();

    return Object.prototype.hasOwnProperty.call(COUNTDOWN_WEEKDAYS, key)
        ? COUNTDOWN_WEEKDAYS[key]
        : -1;

}


function formatCountdownTime(value) {

    const parts = String(value || "").split(":").map(Number);

    if (parts.length !== 2 || parts.some(Number.isNaN)) {
        return "";
    }

    const hour = parts[0];
    const minute = parts[1];
    const suffix = hour >= 12 ? "pm" : "am";
    const displayHour = hour % 12 === 0 ? 12 : hour % 12;

    return `${displayHour}:${String(minute).padStart(2, "0")} ${suffix}`;

}


function formatCountdownDate(value) {

    const parts = parseCountdownDateKey(value);

    if (!parts) {
        return "";
    }

    return (
        `${COUNTDOWN_WEEKDAY_NAMES[countdownWeekdayFromParts(parts)]}, ` +
        `${parts.day} ${COUNTDOWN_MONTH_NAMES[parts.month - 1]} ${parts.year}`
    );

}


function countdownDateRangeLabel(startDate, endDate) {

    const startLabel = formatCountdownDate(startDate);
    const endLabel = formatCountdownDate(endDate);

    if (endDate && endDate !== startDate && endLabel) {
        return `${startLabel} to ${endLabel}`;
    }

    return startLabel;

}


function countdownRecurrenceScheduleLabel(recurrence) {

    const weekday = String(recurrence.weekday || "");
    const displayWeekday = weekday
        ? weekday.charAt(0).toUpperCase() + weekday.slice(1).toLowerCase()
        : "";

    return `${displayWeekday} at ${formatCountdownTime(recurrence.startTime)}`;

}


function countdownCountdownLabel(candidate, nowMs, todayKey) {

    if (
        candidate.startMs !== null &&
        candidate.endMs !== null &&
        candidate.startMs <= nowMs &&
        nowMs < candidate.endMs
    ) {
        return {
            state: "active",
            countdownLabel: "Happening now",
            nextBoundaryMs: candidate.endMs
        };
    }

    if (candidate.startMs !== null && candidate.startMs > nowMs) {
        const remaining = candidate.startMs - nowMs;
        const minutes = Math.max(1, Math.ceil(remaining / 60000));
        const hours = Math.max(1, Math.ceil(remaining / 3600000));
        const days = Math.max(1, Math.ceil(remaining / 86400000));
        let label;

        if (remaining >= 86400000) {
            label = `Starts in ${days} ${days === 1 ? "day" : "days"}`;
        } else if (remaining >= 3600000) {
            label = `Starts in ${hours} ${hours === 1 ? "hour" : "hours"}`;
        } else {
            label = `Starts in ${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
        }

        return {
            state: "upcoming",
            countdownLabel: label,
            nextBoundaryMs: candidate.startMs
        };
    }

    const today =
        candidate.startDate <= todayKey && todayKey <= candidate.endDate;

    if (today) {
        return {
            state: "today",
            countdownLabel: "Time to be confirmed · Today",
            nextBoundaryMs: null
        };
    }

    const startParts = parseCountdownDateKey(candidate.startDate);
    const todayParts = parseCountdownDateKey(todayKey);
    const days = Math.round(
        (
            Date.UTC(startParts.year, startParts.month - 1, startParts.day) -
            Date.UTC(todayParts.year, todayParts.month - 1, todayParts.day)
        ) / 86400000
    );

    return {
        state: "upcoming",
        countdownLabel:
            `Time to be confirmed · In ${days} ${days === 1 ? "day" : "days"}`,
        nextBoundaryMs: null
    };

}


function buildCountdownCandidates(payload, now = new Date()) {

    const gatherings = Array.isArray(payload && payload.gatherings)
        ? payload.gatherings
        : [];
    const candidates = [];

    gatherings.forEach((gathering) => {

        if (!gathering || typeof gathering !== "object") {
            return;
        }

        const kind = gathering.kind;
        const id = gathering.id;

        if (!id || !["service", "programme", "event"].includes(kind)) {
            return;
        }

        if (kind === "event") {

            const sessions = Array.isArray(gathering.sessions)
                ? gathering.sessions
                : [];

            if (sessions.length) {

                sessions.forEach((session) => {

                    const startMs = Date.parse(session.startAt);
                    const endMs = Date.parse(session.endAt);

                    if (!Number.isFinite(startMs) || !Number.isFinite(endMs)) {
                        return;
                    }

                    const startDate = countdownDateKeyFromMs(startMs);
                    const endDate = countdownDateKeyFromMs(endMs);
                    const dayLabel = session.dayLabel
                        ? `${session.dayLabel}: `
                        : "";

                    candidates.push({
                        kind,
                        id,
                        gatheringId: `${kind}:${id}`,
                        stableId: `${kind}:${id}:${session.sessionId || session.startAt}`,
                        name: gathering.name || "Church Event",
                        startDate,
                        endDate,
                        startMs,
                        endMs,
                        hasConfirmedTime: true,
                        scheduleLabel: `${dayLabel}${session.label || ""}`.trim(),
                        dayLabel: session.dayLabel || null,
                        sessionLabel: session.label || null,
                        venue: gathering.venue || null,
                        directionsUrl: gathering.directionsUrl || null,
                        url: gathering.url || null
                    });

                });

                return;

            }

            const startParts = parseCountdownDateKey(gathering.startDate);
            const endParts = parseCountdownDateKey(
                gathering.endDate || gathering.startDate
            );

            if (!startParts) {
                return;
            }

            const startTime = gathering.startTime;
            const endTime = gathering.endTime;
            const hasConfirmedTime = (
                gathering.hasConfirmedTime === true &&
                Boolean(startTime)
            );
            const startMs = hasConfirmedTime
                ? countdownLocalMs(startParts, startTime)
                : null;
            let endMs = null;

            if (hasConfirmedTime && endTime) {
                endMs = countdownLocalMs(endParts || startParts, endTime);

                if (endMs !== null && startMs !== null && endMs <= startMs) {
                    endMs += 86400000;
                }
            }

            const startDate = countdownDateKeyFromMs(startMs ?? (
                Date.UTC(startParts.year, startParts.month - 1, startParts.day) -
                KAMPALA_OFFSET_MS
            ));
            const endDate = endParts
                ? countdownDateKeyFromMs(
                    Date.UTC(endParts.year, endParts.month - 1, endParts.day) -
                    KAMPALA_OFFSET_MS
                )
                : startDate;

            let scheduleLabel = countdownDateRangeLabel(
                startDate,
                gathering.endDate || gathering.startDate
            );

            if (hasConfirmedTime) {
                scheduleLabel = `${formatCountdownDate(startDate)} at ${formatCountdownTime(startTime)}`;
            }

            candidates.push({
                kind,
                id,
                gatheringId: `${kind}:${id}`,
                stableId: `${kind}:${id}:${startDate}`,
                name: gathering.name || "Church Event",
                startDate,
                endDate: endDate || startDate,
                startMs,
                endMs,
                hasConfirmedTime,
                scheduleLabel,
                dayLabel: null,
                sessionLabel: null,
                venue: gathering.venue || null,
                directionsUrl: gathering.directionsUrl || null,
                url: gathering.url || null
            });

            return;

        }

        const recurrence = gathering.recurrence;

        if (!recurrence || typeof recurrence !== "object") {
            return;
        }

        const recurrenceKind = recurrence.type;
        const targetWeekdayIndex = countdownWeekdayIndex(recurrence.weekday);

        if (
            !["weekly", "monthly_last_weekday"].includes(recurrenceKind) ||
            targetWeekdayIndex < 0
        ) {
            return;
        }

        const exceptions = new Map();

        (Array.isArray(gathering.exceptions) ? gathering.exceptions : [])
            .forEach((exception) => {

                if (exception && typeof exception.date === "string") {
                    exceptions.set(exception.date.slice(0, 10), exception);
                }

            });

        const nowMs = now instanceof Date ? now.getTime() : Number(now);
        const todayParts = parseCountdownDateKey(
            countdownDateKeyFromMs(nowMs)
        );
        const baseParts = todayParts || { year: 1970, month: 1, day: 1 };

        for (let offset = -2; offset <= 400; offset += 1) {

            const anchor = shiftDateParts(baseParts, offset);
            const anchorKey = datePartsKey(anchor);

            if (!isOccurrenceDate(
                anchor,
                { recurrenceKind, targetWeekdayIndex }
            )) {
                continue;
            }

            const exception = exceptions.get(anchorKey);

            if (exception && exception.cancelled) {
                continue;
            }

            const startTime = (exception && exception.startTime)
                || recurrence.startTime;
            const endTime = (exception && exception.endTime)
                || recurrence.endTime;
            const explicitStart = exception && exception.startAt
                ? Date.parse(exception.startAt)
                : null;
            const explicitEnd = exception && exception.endAt
                ? Date.parse(exception.endAt)
                : null;
            const startMs = Number.isFinite(explicitStart)
                ? explicitStart
                : countdownLocalMs(anchor, startTime);

            if (startMs === null || !Number.isFinite(startMs)) {
                continue;
            }

            const endOffset = (
                exception && (exception.endTime || exception.startTime)
                    ? (parseHHMM(endTime) <= parseHHMM(startTime) ? 1 : 0)
                    : Number(recurrence.endDayOffset) || 0
            );
            const endMs = Number.isFinite(explicitEnd)
                ? explicitEnd
                : countdownLocalMs(anchor, endTime, endOffset);

            if (endMs === null || !Number.isFinite(endMs)) {
                continue;
            }

            const startDate = countdownDateKeyFromMs(startMs);
            const endDate = countdownDateKeyFromMs(endMs);

            candidates.push({
                kind,
                id,
                gatheringId: `${kind}:${id}`,
                stableId: `${kind}:${id}:${anchorKey}`,
                name: gathering.name || id,
                startDate,
                endDate,
                startMs,
                endMs,
                hasConfirmedTime: true,
                scheduleLabel: countdownRecurrenceScheduleLabel({
                    weekday: recurrence.weekday,
                    startTime
                }),
                dayLabel: null,
                sessionLabel: null,
                venue: gathering.venue || null,
                directionsUrl: gathering.directionsUrl || null,
                url: null
            });

        }

    });

    return candidates;

}


function computeCountdownStatus(candidate, now = new Date()) {

    if (!candidate) {
        return null;
    }

    const nowMs = now instanceof Date ? now.getTime() : Number(now);
    const todayKey = countdownDateKeyFromMs(nowMs);
    const status = countdownCountdownLabel(candidate, nowMs, todayKey);
    const nextBoundaryMs = status.nextBoundaryMs === null
        ? countdownLocalMs(parseCountdownDateKey(todayKey), "00:00", 1)
        : status.nextBoundaryMs;

    return {
        ...candidate,
        ...status,
        nextBoundaryMs
    };

}


function getComingUpNext(payload, now = new Date()) {

    const nowMs = now instanceof Date ? now.getTime() : Number(now);
    const todayKey = countdownDateKeyFromMs(nowMs);
    const candidates = buildCountdownCandidates(payload, now);
    const active = candidates
        .filter((candidate) => (
            candidate.startMs !== null &&
            candidate.endMs !== null &&
            candidate.startMs <= nowMs &&
            nowMs < candidate.endMs
        ))
        .sort((left, right) => (
            left.startMs - right.startMs ||
            left.stableId.localeCompare(right.stableId)
        ));

    if (active.length) {
        return computeCountdownStatus(active[0], now);
    }

    const eligible = candidates
        .filter((candidate) => {

            if (candidate.startMs !== null) {
                return candidate.startMs > nowMs;
            }

            return candidate.endDate >= todayKey;

        })
        .map((candidate) => ({
            candidate,
            effectiveDate: (
                candidate.startMs === null
                    ? (
                        candidate.startDate < todayKey
                            ? todayKey
                            : candidate.startDate
                    )
                    : candidate.startDate
            )
        }))
        .sort((left, right) => (
            left.effectiveDate.localeCompare(right.effectiveDate) ||
            Number(right.candidate.hasConfirmedTime) - Number(left.candidate.hasConfirmedTime) ||
            (left.candidate.startMs ?? 0) - (right.candidate.startMs ?? 0) ||
            left.candidate.stableId.localeCompare(right.candidate.stableId)
        ));

    if (!eligible.length) {
        return null;
    }

    return computeCountdownStatus(eligible[0].candidate, now);

}


function initComingUpNext() {

    const card = document.querySelector("[data-coming-up-next]");
    const dataNode = document.getElementById("coming-up-next-data");

    if (!card || !dataNode) {
        return;
    }

    const content = card.querySelector("[data-countdown-content]");
    const fallback = card.querySelector("[data-countdown-fallback]");
    const nameNode = card.querySelector("[data-countdown-name]");
    const scheduleNode = card.querySelector("[data-countdown-schedule]");
    const statusNode = card.querySelector("[data-countdown-status]");
    const venueNode = card.querySelector("[data-countdown-venue]");
    const directionsNode = card.querySelector("[data-countdown-directions]");
    let payload = null;
    let timer = null;

    try {
        payload = JSON.parse(dataNode.textContent || "{}");
    } catch (error) {
        payload = null;
    }

    function render() {

        let next = null;

        try {
            next = payload ? getComingUpNext(payload, new Date()) : null;
        } catch (error) {
            next = null;
        }

        if (!next) {

            if (content) {
                content.hidden = true;
            }

            if (fallback) {
                fallback.hidden = false;
            }

            return null;

        }

        if (nameNode) {
            nameNode.textContent = next.name || "";
        }

        if (scheduleNode) {
            scheduleNode.textContent = next.scheduleLabel || "";
        }

        if (statusNode) {
            statusNode.textContent = next.countdownLabel || "";
        }

        if (venueNode) {
            venueNode.textContent = next.venue || "";
            venueNode.hidden = !next.venue;
        }

        if (directionsNode) {
            directionsNode.hidden = !next.directionsUrl;

            if (next.directionsUrl) {
                directionsNode.href = next.directionsUrl;
            }
        }

        if (fallback) {
            fallback.hidden = true;
        }

        if (content) {
            content.hidden = false;
        }

        return next;

    }

    function schedule() {

        if (timer !== null) {
            window.clearTimeout(timer);
        }

        const next = render();
        let delay = 60000;

        if (next && Number.isFinite(next.nextBoundaryMs)) {
            delay = Math.min(
                60000,
                Math.max(250, next.nextBoundaryMs - Date.now() + 250)
            );
        }

        timer = window.setTimeout(
            () => {

                render();
                schedule();

            },
            Math.min(delay, MAX_TIMEOUT_MS)
        );

    }

    const refresh = () => {

        render();
        schedule();

    };

    schedule();

    document.addEventListener(
        "visibilitychange",
        () => {

            if (!document.hidden) {
                refresh();
            }

        }
    );

    window.addEventListener("pageshow", refresh);
    window.addEventListener("focus", refresh);

}


function findThanksgivingPhotoIndex(photos, photoId) {

    if (!Array.isArray(photos)) {
        return -1;
    }

    return photos.findIndex(
        (photo) => photo && photo.id === photoId
    );

}


function getThanksgivingPhoto(photos, photoId) {

    const index = findThanksgivingPhotoIndex(photos, photoId);

    return index >= 0 ? photos[index] : null;

}


function getThanksgivingWrapIndex(index, total) {

    if (!Number.isInteger(total) || total <= 0) {
        return -1;
    }

    const numericIndex = Number.isFinite(index) ? Math.trunc(index) : 0;

    return ((numericIndex % total) + total) % total;

}


function getThanksgivingKeyAction(key) {

    if (key === "ArrowLeft") {
        return "previous";
    }

    if (key === "ArrowRight") {
        return "next";
    }

    if (key === "Escape" || key === "Esc") {
        return "close";
    }

    return null;

}


function getThanksgivingSwipeAction(deltaX, deltaY = 0, threshold = 50) {

    if (!Number.isFinite(deltaX) || !Number.isFinite(deltaY)) {
        return null;
    }

    const minimumDistance = Number.isFinite(threshold)
        ? Math.abs(threshold)
        : 50;

    if (
        Math.abs(deltaX) < minimumDistance ||
        Math.abs(deltaX) <= Math.abs(deltaY)
    ) {
        return null;
    }

    return deltaX < 0 ? "next" : "previous";

}


function getThanksgivingPositionLabel(index, total) {

    const wrapped = getThanksgivingWrapIndex(index, total);

    if (wrapped < 0) {
        return "";
    }

    return `${wrapped + 1} of ${total}`;

}


function initThanksgivingGallery() {

    const dialog = document.querySelector(
        "[data-thanksgiving-lightbox]"
    );

    const dataNode = document.getElementById(
        "thanksgiving-gallery-data"
    );

    if (!dialog || !dataNode) {
        return;
    }

    let photos = [];

    try {
        photos = JSON.parse(dataNode.textContent || "[]");
    } catch (error) {
        photos = [];
    }

    if (!Array.isArray(photos)) {
        return;
    }

    photos = photos.filter(
        (photo) => (
            photo &&
            typeof photo.id === "string" &&
            typeof photo.src === "string"
        )
    );

    if (photos.length === 0) {
        return;
    }

    const imageNode = dialog.querySelector(
        "[data-thanksgiving-lightbox-image]"
    );

    const loaderNode = dialog.querySelector(
        "[data-thanksgiving-lightbox-loader]"
    );

    const captionNode = dialog.querySelector(
        "[data-thanksgiving-lightbox-caption]"
    );

    const positionNode = dialog.querySelector(
        "[data-thanksgiving-lightbox-position]"
    );

    const closeButton = dialog.querySelector(
        "[data-thanksgiving-lightbox-close]"
    );

    const prevButton = dialog.querySelector(
        "[data-thanksgiving-lightbox-prev]"
    );

    const nextButton = dialog.querySelector(
        "[data-thanksgiving-lightbox-next]"
    );

    if (
        !imageNode ||
        !captionNode ||
        !positionNode ||
        !closeButton ||
        !prevButton ||
        !nextButton
    ) {
        return;
    }

    let currentIndex = 0;
    let lastTrigger = null;
    let isOpen = false;
    let modalOpen = false;
    let previousBodyOverflow = "";
    let previousHtmlOverflow = "";
    let touchStart = null;

    function setLoaderVisible(visible) {

        if (loaderNode) {
            loaderNode.hidden = !visible;
        }

        if (visible) {
            imageNode.setAttribute("aria-busy", "true");
        } else {
            imageNode.removeAttribute("aria-busy");
        }

    }

    function finishLoading() {

        setLoaderVisible(false);

    }

    imageNode.addEventListener("load", finishLoading);
    imageNode.addEventListener("error", finishLoading);

    function renderPhoto(index) {

        currentIndex = getThanksgivingWrapIndex(index, photos.length);

        if (currentIndex < 0) {
            return;
        }

        const photo = photos[currentIndex];

        setLoaderVisible(true);
        imageNode.src = photo.src;
        imageNode.alt = photo.alt || "";

        if (Number.isFinite(photo.width) && photo.width > 0) {
            imageNode.setAttribute("width", String(photo.width));
        } else {
            imageNode.removeAttribute("width");
        }

        if (Number.isFinite(photo.height) && photo.height > 0) {
            imageNode.setAttribute("height", String(photo.height));
        } else {
            imageNode.removeAttribute("height");
        }

        captionNode.textContent = photo.caption || "";
        captionNode.hidden = !photo.caption;
        positionNode.textContent = getThanksgivingPositionLabel(
            currentIndex,
            photos.length
        );

        if (imageNode.complete) {
            finishLoading();
        }

    }

    function getFocusableElements() {

        return Array.from(
            dialog.querySelectorAll(
                'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
            )
        ).filter(
            (element) => (
                !element.hidden &&
                element.getAttribute("aria-hidden") !== "true"
            )
        );

    }

    function lockScroll() {

        previousBodyOverflow = document.body.style.overflow;
        previousHtmlOverflow = document.documentElement.style.overflow;
        document.body.style.overflow = "hidden";
        document.documentElement.style.overflow = "hidden";

    }

    function unlockScroll() {

        document.body.style.overflow = previousBodyOverflow;
        document.documentElement.style.overflow = previousHtmlOverflow;

    }

    function finishClose() {

        if (!isOpen) {
            return;
        }

        isOpen = false;
        touchStart = null;
        unlockScroll();
        setLoaderVisible(false);
        imageNode.removeAttribute("src");
        imageNode.removeAttribute("width");
        imageNode.removeAttribute("height");
        imageNode.alt = "";
        captionNode.textContent = "";
        captionNode.hidden = true;

        const trigger = lastTrigger;
        lastTrigger = null;

        if (
            trigger &&
            typeof trigger.focus === "function" &&
            document.contains(trigger)
        ) {
            trigger.focus({ preventScroll: true });
        }

    }

    function openGallery(index, trigger) {

        const nextIndex = getThanksgivingWrapIndex(index, photos.length);

        if (nextIndex < 0 || isOpen) {
            return;
        }

        lastTrigger = trigger || document.activeElement;
        renderPhoto(nextIndex);
        lockScroll();
        isOpen = true;
        modalOpen = typeof dialog.showModal === "function";

        try {

            if (modalOpen) {
                if (!dialog.open) {
                    dialog.showModal();
                }
            } else {
                dialog.setAttribute("open", "");
            }

        } catch (error) {
            modalOpen = false;
            dialog.setAttribute("open", "");
        }

        closeButton.focus({ preventScroll: true });

    }

    function closeGallery() {

        if (!isOpen) {
            return;
        }

        if (modalOpen && dialog.open && typeof dialog.close === "function") {

            try {
                dialog.close();
            } catch (error) {
                dialog.removeAttribute("open");
            }

        } else {
            dialog.removeAttribute("open");
        }

        finishClose();

    }

    function handleGalleryKeydown(event) {

        const action = getThanksgivingKeyAction(event.key);

        if (action === "previous") {
            event.preventDefault();
            renderPhoto(currentIndex - 1);
            return;
        }

        if (action === "next") {
            event.preventDefault();
            renderPhoto(currentIndex + 1);
            return;
        }

        if (action === "close") {
            event.preventDefault();
            closeGallery();
            return;
        }

        if (event.key !== "Tab") {
            return;
        }

        const focusable = getFocusableElements();

        if (focusable.length === 0) {
            event.preventDefault();
            return;
        }

        const first = focusable[0];
        const last = focusable[focusable.length - 1];

        if (!dialog.contains(document.activeElement)) {
            event.preventDefault();

            if (event.shiftKey) {
                last.focus({ preventScroll: true });
            } else {
                first.focus({ preventScroll: true });
            }

            return;
        }

        if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last.focus({ preventScroll: true });
        } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first.focus({ preventScroll: true });
        }

    }

    document.addEventListener("click", (event) => {

        if (
            event.defaultPrevented ||
            event.button !== 0 ||
            event.metaKey ||
            event.ctrlKey ||
            event.shiftKey ||
            event.altKey ||
            !(event.target instanceof Element)
        ) {
            return;
        }

        const trigger = event.target.closest(
            "[data-thanksgiving-photo]"
        );

        if (!trigger) {
            return;
        }

        const index = findThanksgivingPhotoIndex(
            photos,
            trigger.dataset.thanksgivingPhoto
        );

        if (index < 0) {
            return;
        }

        event.preventDefault();
        openGallery(index, trigger);

    });

    closeButton.addEventListener("click", closeGallery);

    prevButton.addEventListener("click", () => {

        if (isOpen) {
            renderPhoto(currentIndex - 1);
        }

    });

    nextButton.addEventListener("click", () => {

        if (isOpen) {
            renderPhoto(currentIndex + 1);
        }

    });

    dialog.addEventListener("keydown", handleGalleryKeydown);

    dialog.addEventListener("cancel", (event) => {

        event.preventDefault();
        closeGallery();

    });

    dialog.addEventListener("close", finishClose);

    dialog.addEventListener("click", (event) => {

        if (event.target === dialog) {
            closeGallery();
        }

    });

    dialog.addEventListener("touchstart", (event) => {

        if (event.touches.length !== 1) {
            touchStart = null;
            return;
        }

        touchStart = {
            x: event.touches[0].clientX,
            y: event.touches[0].clientY
        };

    }, { passive: true });

    dialog.addEventListener("touchcancel", () => {
        touchStart = null;
    }, { passive: true });

    dialog.addEventListener("touchend", (event) => {

        if (!touchStart || event.changedTouches.length !== 1) {
            touchStart = null;
            return;
        }

        const touch = event.changedTouches[0];
        const action = getThanksgivingSwipeAction(
            touch.clientX - touchStart.x,
            touch.clientY - touchStart.y
        );

        touchStart = null;

        if (!isOpen || !action) {
            return;
        }

        renderPhoto(
            action === "next" ? currentIndex + 1 : currentIndex - 1
        );

    }, { passive: true });

}


const programmeVisibilityApi = {
    parseHHMM,
    getZonedParts,
    isProgrammeVisible,
    millisecondsUntilNextMidnight,
    buildCountdownCandidates,
    computeCountdownStatus,
    getComingUpNext
};


const thanksgivingGalleryApi = {
    findThanksgivingPhotoIndex,
    getThanksgivingPhoto,
    getThanksgivingWrapIndex,
    getThanksgivingKeyAction,
    getThanksgivingSwipeAction,
    getThanksgivingPositionLabel
};


const BIBLE_ARTWORK_STATES = Object.freeze({
    STATIC: "static",
    PAUSED: "paused",
    PLAYING: "playing"
});

const BIBLE_ARTWORK_INITIAL_STATE = Object.freeze({
    hasUserPaused: false,
    webMAvailable: true,
    posterAvailable: true
});

function reduceBibleArtworkState(state, event) {
    const current = state && typeof state === "object"
        ? state
        : BIBLE_ARTWORK_INITIAL_STATE;

    if (!event || typeof event.type !== "string") {
        return current;
    }

    switch (event.type) {
        case "manual-pause":
            return { ...current, hasUserPaused: true };
        case "manual-play":
            return { ...current, hasUserPaused: false };
        case "webm-error":
            return { ...current, webMAvailable: false };
        case "poster-error":
            return { ...current, posterAvailable: false };
        case "source-ready":
            return {
                ...current,
                webMAvailable: true,
                posterAvailable: true
            };
        default:
            return current;
    }
}

function getBibleArtworkPlaybackPolicy(state, conditions) {
    const current = state && typeof state === "object"
        ? state
        : BIBLE_ARTWORK_INITIAL_STATE;

    const options = conditions && typeof conditions === "object"
        ? conditions
        : {};

    const {
        reducedMotion = false,
        saveData = false,
        effectiveType = "",
        isOffScreen = false,
        isHidden = false,
        hasAnimatedSource = current.webMAvailable !== false,
        hasPoster = current.posterAvailable !== false
    } = options;

    const connectionType = String(effectiveType || "").toLowerCase();
    const dataSaver = saveData === true ||
        connectionType === "slow-2g" ||
        connectionType === "2g";

    if (reducedMotion === true || dataSaver) {
        return {
            state: BIBLE_ARTWORK_STATES.STATIC,
            shouldPlay: false,
            showControls: false,
            reason: reducedMotion ? "reduced-motion" : "data-saver"
        };
    }

    if (hasAnimatedSource !== true || hasPoster !== true) {
        return {
            state: BIBLE_ARTWORK_STATES.STATIC,
            shouldPlay: false,
            showControls: false,
            reason: "missing-media-or-poster"
        };
    }

    if (isOffScreen === true) {
        return {
            state: BIBLE_ARTWORK_STATES.PAUSED,
            shouldPlay: false,
            showControls: true,
            reason: "off-screen"
        };
    }

    if (isHidden === true) {
        return {
            state: BIBLE_ARTWORK_STATES.PAUSED,
            shouldPlay: false,
            showControls: true,
            reason: "tab-hidden"
        };
    }

    if (current.hasUserPaused === true) {
        return {
            state: BIBLE_ARTWORK_STATES.PAUSED,
            shouldPlay: false,
            showControls: true,
            reason: "manual-pause"
        };
    }

    return {
        state: BIBLE_ARTWORK_STATES.PLAYING,
        shouldPlay: true,
        showControls: true,
        reason: "autoplay"
    };
}

const bibleArtworkApi = {
    BIBLE_ARTWORK_STATES,
    BIBLE_ARTWORK_INITIAL_STATE,
    reduceBibleArtworkState,
    getBibleArtworkPlaybackPolicy
};

if (typeof module !== "undefined" && module.exports) {
    module.exports = {
        ...programmeVisibilityApi,
        ...thanksgivingGalleryApi,
        ...bibleArtworkApi
    };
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

    const desktopQuery = window.matchMedia(
        "(min-width: 1024px)"
    );


    function setNavigationState(open) {

        if (!navToggle || !navigation) {
            return;
        }

        const isDesktop = desktopQuery.matches;
        const keepFocusable = open || isDesktop;

        navigation.dataset.open = String(open);

        if (siteHeader) {
            siteHeader.dataset.navOpen = String(open);
        }

        navToggle.setAttribute(
            "aria-expanded",
            String(open)
        );

        navToggle.setAttribute(
            "aria-label",
            open
                ? "Close navigation"
                : "Open navigation"
        );

        if ("inert" in navigation) {
            navigation.inert = !keepFocusable;
        }

        if (keepFocusable) {
            navigation.removeAttribute("aria-hidden");
        } else {
            navigation.setAttribute("aria-hidden", "true");
        }

        const label = navToggle.querySelector(
            "[data-nav-toggle-label]"
        );

        if (label) {
            label.textContent = open
                ? "Close"
                : "Menu";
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


        document.addEventListener(
            "click",
            (event) => {

                if (
                    navigation.dataset.open !== "true"
                ) {
                    return;
                }

                if (
                    navigation.contains(event.target) ||
                    navToggle.contains(event.target)
                ) {
                    return;
                }

                setNavigationState(
                    false
                );

            }
        );


        desktopQuery.addEventListener(
            "change",
            () => {

                setNavigationState(
                    false
                );

            }
        );


        setNavigationState(false);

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


    /*
        C4 - Bible artwork animated WebM controller (future drop-in).

        The template renders this markup only when an approved animated
        WebM + WebP poster pair is configured. With the current static
        fallback there is no [data-bible-artwork-video], so this returns
        immediately and no video or control request is made.
    */
    function initBibleArtwork() {
        const video = document.querySelector("[data-bible-artwork-video]");
        if (!video) {
            return;
        }

        const art = video.closest(".bible-artwork__art");
        const toggle = document.querySelector("[data-bible-artwork-toggle]");
        const poster = art ? art.querySelector(".bible-artwork__poster") : null;

        let state = { ...BIBLE_ARTWORK_INITIAL_STATE };
        let offScreen = false;
        const reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
        const connection = navigator.connection || navigator.mozConnection || null;

        const readConnection = () => ({
            saveData: Boolean(connection && connection.saveData),
            effectiveType: connection && connection.effectiveType ? connection.effectiveType : ""
        });

        const apply = () => {
            const conn = readConnection();
            const policy = getBibleArtworkPlaybackPolicy(state, {
                reducedMotion: reducedMotionQuery.matches,
                saveData: conn.saveData,
                effectiveType: conn.effectiveType,
                isOffScreen: offScreen,
                isHidden: document.hidden,
                hasAnimatedSource: state.webMAvailable,
                hasPoster: state.posterAvailable
            });

            if (art) {
                art.classList.toggle("is-static", policy.state === BIBLE_ARTWORK_STATES.STATIC);
            }

            if (policy.state === BIBLE_ARTWORK_STATES.STATIC) {
                if (!video.paused) {
                    video.pause();
                }
                if (toggle) {
                    toggle.hidden = true;
                }
                return;
            }

            if (toggle) {
                toggle.hidden = false;
                const playing = policy.state === BIBLE_ARTWORK_STATES.PLAYING;
                toggle.textContent = playing ? "Pause" : "Play";
                toggle.setAttribute("aria-pressed", String(playing));
            }

            if (policy.shouldPlay) {
                const result = video.play();
                if (result && typeof result.catch === "function") {
                    result.catch(() => {
                        if (!video.paused) {
                            video.pause();
                        }
                    });
                }
            } else if (!video.paused) {
                video.pause();
            }
        };

        if (toggle) {
            toggle.addEventListener("click", () => {
                if (video.paused) {
                    state = reduceBibleArtworkState(state, { type: "manual-play" });
                    const result = video.play();
                    if (result && typeof result.catch === "function") {
                        result.catch(() => {
                            state = reduceBibleArtworkState(state, { type: "manual-pause" });
                            apply();
                        });
                    }
                } else {
                    state = reduceBibleArtworkState(state, { type: "manual-pause" });
                    video.pause();
                    apply();
                }
            });
        }

        if ("IntersectionObserver" in window && art) {
            const artworkObserver = new IntersectionObserver((entries) => {
                entries.forEach((entry) => {
                    offScreen = !entry.isIntersecting;
                    apply();
                });
            }, { threshold: 0.01 });
            artworkObserver.observe(art);
        }

        document.addEventListener("visibilitychange", apply);
        reducedMotionQuery.addEventListener("change", apply);

        video.addEventListener("error", () => {
            state = reduceBibleArtworkState(state, { type: "webm-error" });
            apply();
        });

        if (poster) {
            poster.addEventListener("error", () => {
                state = reduceBibleArtworkState(state, { type: "poster-error" });
                apply();
            });
        }

        apply();
    }

    initComingUpNext();
    initThanksgivingGallery();
    initBibleArtwork();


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
