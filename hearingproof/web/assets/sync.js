import {
    accept, action, api, badge, choice, clock, columns, element, field, grid, input,
    intValue, muted, notice, panel, required, row, stack, table, title,
} from "./ui.js";

const WINDOW_MS = 1000;

function offsetText(point) {
    const offset = point.recording_ms - point.transcript_ms;
    return `${offset < 0 ? "-" : "+"}${clock(Math.abs(offset))}`;
}

export async function syncView(root, context) {
    const {versions} = await api("/tools/sync");
    const duration = context.recording.duration_ms;
    let current = versions.length ? versions[versions.length - 1].id : null;
    let basis = versions.find(version => version.id === current);
    const points = Object.fromEntries(context.recording.channels.map(channel => [
        channel, (basis?.points[channel] ?? []).map(point => ({...point})),
    ]));
    const channel = choice(context.recording.channels, context.recording.channels[0]);
    const transcript = input("", {type: "number", min: 0, max: duration});
    const original = input("", {type: "number", min: 0, max: duration});
    const reason = input("", {maxlength: 400});
    const basisNote = muted("");
    const working = stack();
    const history = stack();

    function hear(pointChannel, recordingMs) {
        const start = Math.max(0, Math.min(recordingMs - WINDOW_MS, duration - 1));
        const end = Math.min(duration, Math.max(recordingMs + WINDOW_MS, start + 1));
        context.play({start_ms: start, end_ms: end, channel: pointChannel},
            `${pointChannel} around ${clock(recordingMs)}`);
    }

    function renderWorking() {
        basisNote.textContent = basis
            ? `Working copy of ${basis.id} · saved by ${basis.actor} · ${basis.created}`
            : "No calibration saved yet — transcript times are used as recording times.";
        const sections = context.recording.channels.filter(name => points[name].length).map(name =>
            element("section", {class: "card stack"}, element("h3", {}, `${name} channel`),
                table(["Transcript", "Recording", "Offset", "", ""], points[name].map(point => [
                    clock(point.transcript_ms), clock(point.recording_ms), offsetText(point),
                    action("Listen", () => hear(name, point.recording_ms)),
                    action("Remove", () => {
                        points[name].splice(points[name].indexOf(point), 1);
                        renderWorking();
                    }, {class: "remove"}),
                ]))));
        working.replaceChildren(...(sections.length ? sections :
            [muted("No sync points in the working copy. Add verified points below.")]));
    }

    function renderHistory() {
        const entries = versions.map(version => {
            const count = Object.values(version.points).reduce((total, list) => total + list.length, 0);
            return element("article", {class: "card stack"},
                row(element("strong", {}, version.id), version.id === current ? badge("Current") : null),
                muted(`${version.created} · ${version.actor} · ${count} points`),
                muted(version.reason));
        });
        history.replaceChildren(...(entries.length ? entries : [muted("No calibration versions yet.")]));
    }

    const add = action("Add point", accept(() => {
        const transcriptMs = intValue(transcript, "Transcript time");
        const recordingMs = intValue(original, "Recording time");
        if (transcriptMs < 0 || transcriptMs > duration || recordingMs < 0 || recordingMs > duration) {
            throw new Error("Sync points must lie within the recording.");
        }
        points[channel.value].push({transcript_ms: transcriptMs, recording_ms: recordingMs});
        points[channel.value].sort((a, b) => a.transcript_ms - b.transcript_ms);
        transcript.value = "";
        original.value = "";
        renderWorking();
    }));

    const save = action("Save as new calibration", accept(async () => {
        const version = await api("/tools/sync", {
            actor: context.getActor(), reason: required(reason, "calibration reason"),
            points: Object.fromEntries(Object.entries(points).filter(([, list]) => list.length)),
        });
        versions.push(version);
        current = version.id;
        basis = version;
        for (const name of context.recording.channels) {
            points[name] = (version.points[name] ?? []).map(point => ({...point}));
        }
        reason.value = "";
        renderWorking();
        renderHistory();
        notice(`Calibration ${version.id} saved. New quotes, previews and editions now use it.`);
    }), {class: "primary"});

    renderWorking();
    renderHistory();
    title(root, "Sync points",
        muted("Each sync point is a correspondence the editor verified by listening: a transcript " +
            "time and the matching position in the original audio on one channel. Between adjacent " +
            "points the offset interpolates linearly; before the first point it ramps from zero at " +
            "the recording start; beyond the last point the latest offset holds. A quote that spans " +
            "a point maps its start and end in their own segments. Saving creates a new calibration " +
            "version — published editions keep the anchors resolved under the version of their time."),
        columns(
            panel(element("h2", {}, "Working calibration"), basisNote, working,
                element("h3", {}, "Add a verified point"),
                grid(field("Channel", channel), field("Transcript (ms)", transcript),
                    field("Recording (ms)", original)),
                row(add),
                grid(field("Reason for the new calibration", reason, true)),
                row(save)),
            panel(element("h2", {}, "Calibration history"), history)));
}
