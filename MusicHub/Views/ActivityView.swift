import SwiftUI

/// What the server is doing: recent shares, songs on the way, and songs that need a decision
/// (no match found, or a match worth checking). Opened from Settings.
struct ActivityView: View {
    @Environment(Library.self) private var library
    @Environment(Downloads.self) private var downloads
    @State private var jobs: [Job] = []
    @State private var reviewing: Track?
    @State private var picking: Job?

    var body: some View {
        Group {
            List {
                if !library.needsAttention.isEmpty {
                    Section("Needs a look") {
                        ForEach(library.needsAttention) { t in
                            Button { reviewing = t } label: { attentionRow(t) }.buttonStyle(.plain)
                        }
                    }.listRowBackground(Theme.row)
                }
                if !library.inProgress.isEmpty {
                    Section("On the server") {
                        ForEach(library.inProgress) { t in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(t.title.isEmpty ? (t.originUrl ?? "…") : t.title).lineLimit(1)
                                    Text(t.displayArtist).font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                Text(stage(t.status)).font(.caption).foregroundStyle(.secondary)
                                ProgressView().controlSize(.small)
                            }
                        }
                    }.listRowBackground(Theme.row)
                }
                if !downloads.active.isEmpty {
                    Section("Downloading to this iPhone") {
                        ForEach(downloads.active.sorted(by: { $0.key < $1.key }), id: \.key) { id, p in
                            HStack {
                                Text(library.tracks[id]?.title ?? id).lineLimit(1)
                                Spacer()
                                ProgressView(value: p).frame(width: 80)
                            }
                        }
                    }.listRowBackground(Theme.row)
                }
                Section("Recent shares") {
                    ForEach(jobs) { job in
                        VStack(alignment: .leading, spacing: 2) {
                            HStack {
                                Image(systemName: icon(job.status)).foregroundStyle(job.status == "failed" ? .red : .secondary)
                                Text(job.title ?? job.url ?? job.text ?? "").lineLimit(1)
                            }
                            if let m = job.message { Text(m).font(.caption).foregroundStyle(.secondary) }
                            if job.status == "choose" {
                                Button("Pick the episode") { picking = job }
                                    .font(.callout.weight(.medium)).buttonStyle(.bordered).padding(.top, 4)
                            }
                        }
                    }
                }.listRowBackground(Theme.row)
            }
            .themed()
            .navigationTitle("Activity")
            .refreshable { await load() }
            .task { await load() }
            .task(id: library.rev) { await loadJobs() }
            .sheet(item: $reviewing) { ReviewView(track: $0) }
            .sheet(item: $picking) { job in
                NavigationStack {
                    EpisodePicker(job: job) {
                        picking = nil
                        Task { await loadJobs() }
                    }
                    .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Later") { picking = nil } } }
                }
            }
        }
    }

    private func attentionRow(_ t: Track) -> some View {
        HStack(spacing: 12) {
            Image(systemName: t.status == "failed" ? "exclamationmark.triangle.fill" : "questionmark.circle.fill")
                .foregroundStyle(t.status == "failed" ? .red : .orange)
            VStack(alignment: .leading, spacing: 2) {
                Text(t.title.isEmpty ? "Untitled" : t.title).lineLimit(1)
                Text(t.status == "failed" ? (t.error ?? "Not found") : "Check this match: \(t.qualityLabel)")
                    .font(.caption).foregroundStyle(.secondary).lineLimit(2)
            }
        }
    }

    private func load() async {
        await library.sync()
        await loadJobs()
    }

    private func loadJobs() async {
        if let api = try? API(), let list: [Job] = try? await api.get("v1/jobs") { jobs = list }
    }

    private func stage(_ s: String) -> String {
        ["queued": "Waiting", "matching": "Searching", "downloading": "Downloading"][s] ?? s
    }

    private func icon(_ s: String) -> String {
        ["queued": "clock", "running": "arrow.triangle.2.circlepath", "done": "checkmark.circle", "failed": "xmark.octagon",
         "choose": "list.number"][s] ?? "circle"
    }
}

/// A song that failed or might be the wrong version: keep it, retry, or pick another version.
struct ReviewView: View {
    @Environment(Library.self) private var library
    @Environment(Player.self) private var player
    @Environment(\.dismiss) private var dismiss
    let track: Track
    @State private var candidates: [String: [Candidate]] = [:]
    @State private var loading = true
    @State private var error: String?
    @State private var clip = ClipPlayer()
    @State private var query = ""
    @State private var searchedFor: String?

    private var clipStart: Double { ClipPlayer.start(for: track.duration) }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(track.title).font(.headline)
                        Text(track.displayArtist).foregroundStyle(.secondary)
                        if let e = track.error { Text(e).font(.caption).foregroundStyle(.red) }
                        if track.status == "review" { Text("Downloaded: \(track.qualityLabel)").font(.caption) }
                        if let url = track.originUrl { Text(url).font(.caption2).foregroundStyle(.secondary) }
                    }
                    if track.status == "review" {
                        Button("This is the right song") { act { try await library.accept(track) } }
                    }
                    Button("Try again") { act { try await library.retry(track) } }
                    Button("Remove", role: .destructive) { act { try await library.delete(track) } }
                }.listRowBackground(Theme.row)
                if track.originSource != nil || track.isPlayable {
                    Section {
                        if let origin = track.originSource {
                            clipRow("As you shared it", detail: Source.name(origin) + (origin == "apple" ? " · Apple's preview" : ""),
                                    key: "original", path: "v1/tracks/\(track.id)/clip/original",
                                    start: origin == "apple" ? nil : clipStart)
                        }
                        if track.isPlayable {
                            clipRow("Downloaded", detail: track.qualityLabel, key: "download",
                                    path: "v1/tracks/\(track.id)/clip", start: clipStart)
                        }
                        if let e = clip.error { Text(e).font(.caption).foregroundStyle(.red) }
                    } header: {
                        Text("Compare")
                    } footer: {
                        Text("30-second clips from the same point in the song (Apple's preview is its own part).")
                    }.listRowBackground(Theme.row)
                }
                ForEach(Source.all, id: \.self) { source in
                    if let list = candidates[source], !list.isEmpty {
                        Section(searchedFor.map { "\(Source.name(source)): “\($0)”" } ?? "Use a version from \(Source.name(source))") {
                            ForEach(list) { c in
                                HStack {
                                    Button { act { try await library.replace(track, with: c) } } label: {
                                        VStack(alignment: .leading) {
                                            Text(c.title).lineLimit(1)
                                            Text("\(c.artist)\(c.duration.map { " · " + String(format: "%d:%02d", Int($0) / 60, Int($0) % 60) } ?? "")")
                                                .font(.caption).foregroundStyle(.secondary)
                                        }
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .contentShape(Rectangle())
                                    }
                                    .buttonStyle(.borderless)
                                    .tint(.primary)
                                    if let sid = c.sourceId {
                                        clipButton(key: c.id, path: "v1/clip/\(c.source)/\(sid)", start: clipStart)
                                    }
                                }
                            }
                        }.listRowBackground(Theme.row)
                    }
                }
                if loading { ProgressView() }
                if !loading && candidates.values.allSatisfy(\.isEmpty) {
                    Text(searchedFor == nil ? "No other versions found. Search for the song above, in any language."
                                            : "Nothing found for “\(searchedFor!)”.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if let error { Text(error).foregroundStyle(.red) }
            }
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always),
                        prompt: "Search NetEase and YouTube")
            .onSubmit(of: .search) { search() }
            .themed()
            .navigationTitle("Check Song")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
            .task {
                defer { loading = false }
                if let api = try? API() {
                    candidates = (try? await api.get("v1/tracks/\(track.id)/candidates")) ?? [:]
                }
            }
            .onDisappear { clip.stop() }
        }
    }

    /// Search every source for the song (any name, any language), to pick the right version.
    private func search() {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { return }
        clip.stop()
        loading = true
        candidates = [:]
        Task {
            defer { loading = false }
            do {
                candidates = try await API().get("v1/search", query: [URLQueryItem(name: "q", value: q)])
                searchedFor = q
            } catch {
                self.error = error.localizedDescription
            }
        }
    }

    private func clipRow(_ title: String, detail: String, key: String, path: String, start: Double?) -> some View {
        HStack {
            VStack(alignment: .leading) {
                Text(title)
                Text(detail).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            clipButton(key: key, path: path, start: start)
        }
    }

    private func clipButton(key: String, path: String, start: Double?) -> some View {
        Button {
            clip.toggle(key, path: path, start: start, pausing: player)
        } label: {
            Group {
                if clip.loading == key {
                    ProgressView()
                } else {
                    Image(systemName: clip.playing == key ? "stop.circle.fill" : "play.circle")
                        .font(.title2)
                }
            }
            .frame(width: 32, height: 32)
        }
        .buttonStyle(.borderless)
        .accessibilityLabel(clip.playing == key ? "Stop clip" : "Play clip")
    }

    private func act(_ work: @escaping () async throws -> Void) {
        clip.stop()
        Task {
            do { try await work(); dismiss() } catch { self.error = error.localizedDescription }
        }
    }
}
