"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const countdown = require("../src/assets/js/main.js");

const sundayService = {
    kind: "service",
    id: "sunday-first-service",
    name: "Sunday First Service",
    venue: "At Church",
    directionsUrl: "https://maps.app.goo.gl/1zDh24Ci9dNc55Hf6",
    recurrence: {
        type: "weekly",
        weekday: "Sunday",
        startTime: "08:00",
        endTime: "10:00",
        endDayOffset: 0,
        timezone: "Africa/Kampala"
    },
    exceptions: []
};

const wednesday = {
    kind: "programme",
    id: "wednesday-overnight-prayers",
    name: "Wednesday Overnight Prayers",
    venue: "At Church",
    directionsUrl: "https://maps.app.goo.gl/1zDh24Ci9dNc55Hf6",
    recurrence: {
        type: "weekly",
        weekday: "Wednesday",
        startTime: "20:00",
        endTime: "04:00",
        endDayOffset: 1,
        timezone: "Africa/Kampala"
    },
    exceptions: []
};

const lastFriday = {
    kind: "programme",
    id: "last-friday-overnight-prayers",
    name: "Last Friday Overnight Prayers",
    venue: "At Church",
    directionsUrl: "https://maps.app.goo.gl/1zDh24Ci9dNc55Hf6",
    recurrence: {
        type: "monthly_last_weekday",
        weekday: "Friday",
        startTime: "20:00",
        endTime: "04:00",
        endDayOffset: 1,
        timezone: "Africa/Kampala"
    },
    exceptions: []
};

function payload(gatherings) {
    return {
        timezone: "Africa/Kampala",
        programmesUrl: "/programmes/",
        directionsUrl: "https://maps.app.goo.gl/1zDh24Ci9dNc55Hf6",
        gatherings
    };
}

function event(overrides) {
    return {
        kind: "event",
        id: "prayer-night",
        name: "Prayer Night",
        venue: "Main Hall",
        directionsUrl: null,
        url: "/events/#prayer-night",
        startDate: "2027-03-01",
        endDate: "2027-03-01",
        startTime: null,
        endTime: null,
        hasConfirmedTime: false,
        sessions: [],
        ...overrides
    };
}

test("Kampala Sunday service countdown and active boundaries", () => {
    const data = payload([sundayService]);
    const before = countdown.getComingUpNext(
        data,
        new Date("2027-03-07T04:00:00Z")
    );
    assert.equal(before.name, "Sunday First Service");
    assert.equal(before.startDate, "2027-03-07");
    assert.equal(before.countdownLabel, "Starts in 1 hour");
    assert.equal(before.scheduleLabel, "Sunday at 8:00 am");

    const active = countdown.getComingUpNext(
        data,
        new Date("2027-03-07T05:30:00Z")
    );
    assert.equal(active.state, "active");
    assert.equal(active.countdownLabel, "Happening now");

    const ended = countdown.getComingUpNext(
        data,
        new Date("2027-03-07T07:00:00Z")
    );
    assert.equal(ended.startDate, "2027-03-14");
    assert.equal(ended.state, "upcoming");
    assert.equal(ended.countdownLabel, "Starts in 7 days");
});

test("Wednesday overnight stays active through Thursday morning", () => {
    const data = payload([wednesday]);
    const activeStart = countdown.getComingUpNext(
        data,
        new Date("2026-12-30T17:00:00Z")
    );
    assert.equal(activeStart.state, "active");
    assert.equal(activeStart.startDate, "2026-12-30");
    assert.equal(activeStart.endDate, "2026-12-31");

    const activeLate = countdown.getComingUpNext(
        data,
        new Date("2026-12-31T00:59:59Z")
    );
    assert.equal(activeLate.state, "active");
    assert.equal(activeLate.countdownLabel, "Happening now");

    const nextWeek = countdown.getComingUpNext(
        data,
        new Date("2026-12-31T01:00:00Z")
    );
    assert.equal(nextWeek.state, "upcoming");
    assert.equal(nextWeek.startDate, "2027-01-06");
    assert.equal(nextWeek.scheduleLabel, "Wednesday at 8:00 pm");
});

test("last Friday recurrence respects month length and leap year", () => {
    const data = payload([lastFriday]);
    const january = countdown.getComingUpNext(
        data,
        new Date("2027-01-20T12:00:00Z")
    );
    assert.equal(january.startDate, "2027-01-29");

    const afterJanuary = countdown.getComingUpNext(
        data,
        new Date("2027-01-30T01:00:00Z")
    );
    assert.equal(afterJanuary.startDate, "2027-02-26");

    const february = countdown.getComingUpNext(
        data,
        new Date("2027-02-01T12:00:00Z")
    );
    assert.equal(february.startDate, "2027-02-26");

    const leapFebruary = countdown.getComingUpNext(
        data,
        new Date("2028-02-01T12:00:00Z")
    );
    assert.equal(leapFebruary.startDate, "2028-02-25");
});

test("cancelled and rescheduled recurrence exceptions are honored", () => {
    const cancelled = payload([
        {
            ...sundayService,
            exceptions: [{ date: "2027-03-07", cancelled: true }]
        }
    ]);
    const skipped = countdown.getComingUpNext(
        cancelled,
        new Date("2027-03-06T12:00:00Z")
    );
    assert.equal(skipped.startDate, "2027-03-14");

    const rescheduled = payload([
        {
            ...sundayService,
            exceptions: [
                {
                    date: "2027-03-07",
                    cancelled: false,
                    startTime: "09:30",
                    endTime: "11:30"
                }
            ]
        }
    ]);
    const moved = countdown.getComingUpNext(
        rescheduled,
        new Date("2027-03-07T05:00:00Z")
    );
    assert.equal(moved.startDate, "2027-03-07");
    assert.equal(moved.startMs, Date.parse("2027-03-07T06:30:00Z"));
    assert.equal(moved.endMs, Date.parse("2027-03-07T08:30:00Z"));

    const explicit = payload([
        {
            ...sundayService,
            exceptions: [
                {
                    date: "2027-03-07",
                    cancelled: false,
                    startAt: "2027-03-07T15:00:00+03:00",
                    endAt: "2027-03-07T17:00:00+03:00"
                }
            ]
        }
    ]);
    const explicitNext = countdown.getComingUpNext(
        explicit,
        new Date("2027-03-07T12:30:00Z")
    );
    assert.equal(explicitNext.state, "active");
    assert.equal(explicitNext.startDate, "2027-03-07");
});

test("date-only and start-only events never invent a time", () => {
    const timed = payload([
        event({
            startDate: "2027-03-04",
            endDate: "2027-03-04"
        })
    ]);
    const before = countdown.getComingUpNext(
        timed,
        new Date("2027-03-01T12:00:00Z")
    );
    assert.equal(before.countdownLabel, "Time to be confirmed · In 3 days");
    assert.equal(before.scheduleLabel, "Thursday, 4 March 2027");
    assert.equal(before.hasConfirmedTime, false);

    const today = countdown.getComingUpNext(
        timed,
        new Date("2027-03-04T12:00:00Z")
    );
    assert.equal(today.countdownLabel, "Time to be confirmed · Today");
    assert.equal(today.state, "today");

    const past = countdown.getComingUpNext(
        timed,
        new Date("2027-03-05T12:00:00Z")
    );
    assert.equal(past, null);

    const startOnly = payload([
        event({
            startDate: "2027-03-04",
            endDate: "2027-03-04",
            startTime: "15:00",
            endTime: null,
            hasConfirmedTime: true
        })
    ]);
    const startOnlyNext = countdown.getComingUpNext(
        startOnly,
        new Date("2027-03-04T11:59:59Z")
    );
    assert.equal(startOnlyNext.state, "upcoming");
    assert.equal(startOnlyNext.countdownLabel, "Starts in 1 minute");
    assert.equal(
        startOnlyNext.scheduleLabel,
        "Thursday, 4 March 2027 at 3:00 pm"
    );
    assert.equal(
        countdown.getComingUpNext(
            startOnly,
            new Date("2027-03-04T12:00:00Z")
        ),
        null
    );

    const missingDate = payload([
        event({
            startDate: null,
            endDate: null
        })
    ]);
    assert.equal(
        countdown.getComingUpNext(
            missingDate,
            new Date("2027-03-01T12:00:00Z")
        ),
        null
    );
});

test("sessions, date ranges and selection tie-breaks", () => {
    const sessions = payload([
        event({
            id: "conference",
            name: "Church Conference",
            startDate: "2027-07-09",
            endDate: "2027-07-11",
            sessions: [
                {
                    sessionId: "night-2",
                    programmeDayId: "day-2",
                    startAt: "2027-07-10T20:00:00+03:00",
                    endAt: "2027-07-11T04:00:00+03:00",
                    label: "Saturday, 10 July 2027 at 8:00 pm to 4:00 am",
                    dayLabel: "Day 2 of 3"
                },
                {
                    sessionId: "night-1",
                    programmeDayId: "day-1",
                    startAt: "2027-07-09T20:00:00+03:00",
                    endAt: "2027-07-10T04:00:00+03:00",
                    label: "Friday, 9 July 2027 at 8:00 pm to 4:00 am",
                    dayLabel: "Day 1 of 3"
                }
            ]
        })
    ]);
    const selected = countdown.getComingUpNext(
        sessions,
        new Date("2027-07-09T18:00:00Z")
    );
    assert.equal(selected.name, "Church Conference");
    assert.equal(selected.scheduleLabel.startsWith("Day 1 of 3:"), true);
    assert.equal(selected.state, "active");

    const range = payload([
        event({
            startDate: "2027-07-09",
            endDate: "2027-07-11"
        })
    ]);
    assert.equal(
        countdown.getComingUpNext(
            range,
            new Date("2027-07-01T12:00:00Z")
        ).scheduleLabel,
        "Friday, 9 July 2027 to Sunday, 11 July 2027"
    );

    const sameDay = payload([
        event({
            id: "z-untimed",
            name: "Untimed Gathering",
            startDate: "2027-03-07"
        }),
        event({
            id: "a-timed",
            name: "Timed Gathering",
            startDate: "2027-03-07",
            startTime: "15:00",
            endTime: "17:00",
            hasConfirmedTime: true
        }),
        sundayService
    ]);
    assert.equal(
        countdown.getComingUpNext(
            sameDay,
            new Date("2027-03-07T03:00:00Z")
        ).id,
        "sunday-first-service"
    );
    const afterService = countdown.getComingUpNext(
        sameDay,
        new Date("2027-03-07T07:00:00Z")
    );
    assert.equal(afterService.id, "a-timed");
    assert.equal(afterService.countdownLabel, "Starts in 5 hours");
});

test("required Sunday timetable transitions at Kampala clock times", () => {
    const services = payload([
        {
            ...sundayService,
            id: "sunday-second-service",
            name: "Sunday Second Service",
            recurrence: {
                ...sundayService.recurrence,
                startTime: "10:30",
                endTime: "13:00"
            }
        },
        sundayService
    ]);
    const sundayAt = (hhmm) => new Date(
        `2027-03-07T${hhmm}:00+03:00`
    );

    const firstAtSeven = countdown.getComingUpNext(
        services,
        sundayAt("07:00")
    );
    assert.equal(firstAtSeven.id, "sunday-first-service");
    assert.equal(firstAtSeven.countdownLabel, "Starts in 1 hour");

    const firstActive = countdown.getComingUpNext(
        services,
        sundayAt("08:00")
    );
    assert.equal(firstActive.id, "sunday-first-service");
    assert.equal(firstActive.countdownLabel, "Happening now");

    const secondAtTen = countdown.getComingUpNext(
        services,
        sundayAt("10:00")
    );
    assert.equal(secondAtTen.id, "sunday-second-service");
    assert.equal(secondAtTen.countdownLabel, "Starts in 30 minutes");

    const secondActive = countdown.getComingUpNext(
        services,
        sundayAt("10:30")
    );
    assert.equal(secondActive.id, "sunday-second-service");
    assert.equal(secondActive.countdownLabel, "Happening now");

    const afterServices = countdown.getComingUpNext(
        services,
        sundayAt("13:00")
    );
    assert.equal(afterServices.startDate, "2027-03-14");
    assert.equal(afterServices.state, "upcoming");
});

test("Wednesday overnight timetable transitions at Kampala clock times", () => {
    const data = payload([wednesday]);
    const at = (value) => new Date(value);
    assert.equal(
        countdown.getComingUpNext(
            data,
            at("2026-12-30T19:00:00+03:00")
        ).countdownLabel,
        "Starts in 1 hour"
    );
    assert.equal(
        countdown.getComingUpNext(
            data,
            at("2026-12-30T20:00:00+03:00")
        ).countdownLabel,
        "Happening now"
    );
    assert.equal(
        countdown.getComingUpNext(
            data,
            at("2026-12-31T03:59:00+03:00")
        ).countdownLabel,
        "Happening now"
    );
    const advanced = countdown.getComingUpNext(
        data,
        at("2026-12-31T04:00:00+03:00")
    );
    assert.equal(advanced.state, "upcoming");
    assert.equal(advanced.startDate, "2027-01-06");
});

test("empty payload returns no selection", () => {
    assert.equal(
        countdown.getComingUpNext(
            payload([]),
            new Date("2027-03-07T12:00:00Z")
        ),
        null
    );
    assert.equal(
        countdown.getComingUpNext(
            { gatherings: [] },
            new Date("2027-03-07T12:00:00Z")
        ),
        null
    );
});
