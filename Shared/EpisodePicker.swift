import SwiftUI

/// A shared Bilibili video with several episodes (分P): which ones are the songs. The episode the
/// link was on is picked to start with. Used by the share sheet and by Activity.
struct EpisodePicker: View {
    let job: Job
    var onDone: () -> Void = {}
    @State private var picked: Set<Int> = []
    @State private var sending = false
    @State private var error: String?

    private var pages: [Episode] { job.choices?.pages ?? [] }

    var body: some View {
        List {
            Section {
                ForEach(pages) { episode in
                    Button {
                        if picked.contains(episode.page) { picked.remove(episode.page) } else { picked.insert(episode.page) }
                    } label: {
                        HStack(spacing: 12) {
                            Text("P\(episode.page)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                                .frame(minWidth: 30, alignment: .leading)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(episode.part.isEmpty ? "Episode \(episode.page)" : episode.part).lineLimit(2)
                                if let d = episode.duration, d > 0 {
                                    Text(Duration.seconds(d).formatted(.time(pattern: d >= 3600 ? .hourMinuteSecond : .minuteSecond)))
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                            Spacer()
                            Image(systemName: picked.contains(episode.page) ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(picked.contains(episode.page) ? Color.accentColor : .secondary)
                                .contentTransition(.symbolEffect(.replace))
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            } header: {
                Text(job.title ?? "Bilibili video")
            } footer: {
                Text("This video has \(pages.count) episodes. Pick the song (or several: each becomes its own song).")
            }
            if let error { Text(error).foregroundStyle(.red).font(.callout) }
        }
        .navigationTitle("Pick the episode")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                if sending { ProgressView() } else {
                    Button(picked.count > 1 ? "Add \(picked.count)" : "Add") { send() }.disabled(picked.isEmpty)
                }
            }
        }
        .onAppear {
            if picked.isEmpty, let linked = job.choices?.linked, pages.contains(where: { $0.page == linked }) {
                picked = [linked]
            }
        }
    }

    private func send() {
        sending = true
        error = nil
        Task {
            do {
                _ = try await API().choose(job: job.id, pages: picked.sorted())
                onDone()
            } catch {
                self.error = error.localizedDescription
                sending = false
            }
        }
    }
}
