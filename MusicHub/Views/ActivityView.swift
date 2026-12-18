import SwiftUI

/// What the server is doing: recent shares, songs on the way, and songs that need a decision
/// (no match found, or a match worth checking).
struct ActivityView: View {
    @Environment(Library.self) private var library
    @Environment(Downloads.self) private var downloads
    @State private var jobs: [Job] = []
    @State private var reviewing: Track?

    var body: some View {
        NavigationStack {
            List {
                if !library.needsAttention.isEmpty {
                    Section("Needs a look") {
                        ForEach(library.needsAttention) { t in
                            Button { reviewing = t } label: { attentionRow(t) }.buttonStyle(.plain)
                        }
                    }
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
                    }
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
                    }
                }
                Section("Recent shares") {
                    ForEach(jobs) { job in
                        VStack(alignment: .leading, spacing: 2) {
                            HStack {
                                Image(systemName: icon(job.status)).foregroundStyle(job.status == "failed" ? .red : .secondary)
                                Text(job.title ?? job.url ?? job.text ?? "").lineLimit(1)
                            }
                            if let m = job.message { Text(m).font(.caption).foregroundStyle(.secondary) }
                        }
                    }
                }
            }
            .navigationTitle("Activity")
            .refreshable { await load() }
            .task { await load() }
            .task(id: library.rev) { await loadJobs() }
            .sheet(item: $reviewing) { ReviewView(track: $0) }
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
        ["queued": "clock", "running": "arrow.triangle.2.circlepath", "done": "checkmark.circle", "failed": "xmark.octagon"][s] ?? "circle"
    }
}

/// A song that failed or might be the wrong version: keep it, retry, or pick another version.
struct ReviewView: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let track: Track
    @State private var candidates: [String: [Candidate]] = [:]
    @State private var loading = true
    @State private var error: String?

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
                }
                ForEach(Source.all, id: \.self) { source in
                    if let list = candidates[source], !list.isEmpty {
                        Section("Use a version from \(Source.name(source))") {
                            ForEach(list) { c in
                                Button { act { try await library.replace(track, with: c) } } label: {
                                    VStack(alignment: .leading) {
                                        Text(c.title).lineLimit(1)
                                        Text("\(c.artist)\(c.duration.map { " · " + String(format: "%d:%02d", Int($0) / 60, Int($0) % 60) } ?? "")")
                                            .font(.caption).foregroundStyle(.secondary)
                                    }
                                }
                            }
                        }
                    }
                }
                if loading { ProgressView() }
                if let error { Text(error).foregroundStyle(.red) }
            }
            .navigationTitle("Check Song")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
            .task {
                defer { loading = false }
                if let api = try? API() {
                    candidates = (try? await api.get("v1/tracks/\(track.id)/candidates")) ?? [:]
                }
            }
        }
    }

    private func act(_ work: @escaping () async throws -> Void) {
        Task {
            do { try await work(); dismiss() } catch { self.error = error.localizedDescription }
        }
    }
}
