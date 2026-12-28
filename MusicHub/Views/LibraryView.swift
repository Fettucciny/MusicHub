import SwiftUI

struct LibraryView: View {
    @Environment(Library.self) private var library
    @State private var section = Shelf.songs
    @State private var filter = ""
    @State private var newPlaylist = false
    @State private var newName = ""

    enum Shelf: String, CaseIterable { case songs = "Songs", albums = "Albums", playlists = "Playlists" }

    var body: some View {
        NavigationStack {
            List {
                Picker("Show", selection: $section) {
                    ForEach(Shelf.allCases, id: \.self) { Text($0.rawValue) }
                }
                .pickerStyle(.segmented)
                .listRowSeparator(.hidden)
                switch section {
                case .songs: songs
                case .albums: albums
                case .playlists: playlists
                }
            }
            .listStyle(.plain)
            .themed()
            .navigationTitle("Library")
            .playerBarItems()
            .searchable(text: $filter, prompt: "Songs, artists, albums")
            .refreshable { await library.sync() }
            .toolbar {
                if section == .playlists {
                    Button { newPlaylist = true } label: { Image(systemName: "plus") }
                }
            }
            .alert("New Playlist", isPresented: $newPlaylist) {
                TextField("Name", text: $newName)
                Button("Create") { let name = newName; newName = ""; library.attempt { try await library.createPlaylist(name: name) } }
                Button("Cancel", role: .cancel) { newName = "" }
            }
            .navigationDestination(for: Playlist.self) { PlaylistView(playlistId: $0.id) }
            .navigationDestination(for: Library.Album.self) { AlbumView(album: $0) }
            .overlay {
                if library.tracks.isEmpty {
                    ContentUnavailableView("No music yet", systemImage: "music.note",
                                           description: Text("Share a song or playlist from YouTube, NetEase or Apple Music and choose MusicHub."))
                }
            }
        }
    }

    private var filteredSongs: [Track] {
        let q = filter.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { return library.songs }
        return library.songs.filter {
            $0.title.localizedCaseInsensitiveContains(q) || $0.artist.localizedCaseInsensitiveContains(q)
                || $0.album.localizedCaseInsensitiveContains(q)
        }
    }

    @ViewBuilder private var songs: some View {
        let list = filteredSongs
        if !list.isEmpty {
            PlayShuffleRow(tracks: list)
        }
        ForEach(list) { track in
            SongRow(track: track, context: list)
        }
    }

    @ViewBuilder private var albums: some View {
        let q = filter.trimmingCharacters(in: .whitespaces)
        ForEach(library.albums.filter { q.isEmpty || $0.name.localizedCaseInsensitiveContains(q)
            || $0.artist.localizedCaseInsensitiveContains(q) }) { album in
            NavigationLink(value: album) {
                HStack(spacing: 12) {
                    ArtworkView(name: album.artwork, size: 56)
                    VStack(alignment: .leading) {
                        Text(album.name).lineLimit(1)
                        Text("\(album.artist) · \(album.tracks.count) songs").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    @ViewBuilder private var playlists: some View {
        let q = filter.trimmingCharacters(in: .whitespaces)
        ForEach(library.sortedPlaylists.filter { q.isEmpty || $0.name.localizedCaseInsensitiveContains(q) }) { playlist in
            NavigationLink(value: playlist) {
                HStack(spacing: 12) {
                    ArtworkView(name: library.tracks(in: playlist).first(where: { $0.artwork != nil })?.artwork, size: 56)
                    VStack(alignment: .leading) {
                        Text(playlist.name).lineLimit(1)
                        Text("\(playlist.trackIds.count) songs").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            .swipeActions {
                Button("Delete", role: .destructive) { library.attempt { try await library.delete(playlist) } }
            }
        }
    }
}

struct PlayShuffleRow: View {
    @Environment(Player.self) private var player
    let tracks: [Track]

    var body: some View {
        HStack(spacing: 12) {
            Button { player.play(tracks) } label: { Label("Play", systemImage: "play.fill").frame(maxWidth: .infinity) }
            Button { player.play(tracks, shuffled: true) } label: { Label("Shuffle", systemImage: "shuffle").frame(maxWidth: .infinity) }
        }
        .buttonStyle(.bordered)
        .listRowSeparator(.hidden)
    }
}

struct SongRow: View {
    @Environment(Library.self) private var library
    @Environment(Downloads.self) private var downloads
    @Environment(Player.self) private var player
    let track: Track
    let context: [Track]
    var playlist: Playlist?
    var opensPlayer = false         // in search: a tap also brings up the player
    @Environment(\.openPlayer) private var openPlayer
    @State private var editing = false

    var body: some View {
        Button {
            player.play(context, startAt: track)
            if opensPlayer { openPlayer() }
        } label: {
            HStack(spacing: 12) {
                ArtworkView(name: track.artwork, size: 44)
                VStack(alignment: .leading, spacing: 2) {
                    Text(track.title).lineLimit(1)
                        .foregroundStyle(player.current?.id == track.id ? Color.accentColor : .primary)
                    Text(track.displayArtist).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
                if player.current?.id == track.id {
                    PlayingBars(playing: player.isPlaying).transition(.scale.combined(with: .opacity))
                }
                statusIcon
            }
        }
        .buttonStyle(.plain)
        .contextMenu {
            Button { player.playNext(track) } label: { Label("Play Next", systemImage: "text.insert") }
            Button { player.addToQueue(track) } label: { Label("Add to Queue", systemImage: "text.append") }
            PlaylistMenu(trackId: track.id) { p in library.attempt { try await library.add(track, to: p) } } label: {
                Label("Add to Playlist", systemImage: "music.note.list")
            }
            Button { editing = true } label: { Label("Edit Details", systemImage: "pencil") }
            if let playlist {
                Button(role: .destructive) {
                    library.attempt { try await library.setTracks(playlist.trackIds.filter { $0 != track.id }, of: playlist) }
                } label: { Label("Remove from Playlist", systemImage: "minus.circle") }
            }
            Button(role: .destructive) { library.attempt { try await library.delete(track) } } label: {
                Label("Delete from Library", systemImage: "trash")
            }
        }
        .sheet(isPresented: $editing) { EditTrackView(track: track) }
    }

    @ViewBuilder private var statusIcon: some View {
        if let p = downloads.active[track.id] {
            ProgressView(value: p).progressViewStyle(.circular).controlSize(.small)
        } else if !downloads.isDownloaded(track) {
            Image(systemName: "icloud.and.arrow.down").foregroundStyle(.secondary)
        } else if track.status == "review" {
            Image(systemName: "questionmark.circle").foregroundStyle(.orange)
        }
    }
}

struct EditTrackView: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let track: Track
    @State private var title = ""
    @State private var artist = ""
    @State private var album = ""
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                TextField("Title", text: $title)
                TextField("Artist", text: $artist)
                TextField("Album", text: $album)
                Section("File") {
                    Text(track.qualityLabel).foregroundStyle(.secondary)
                    if let url = track.originUrl { Text(url).font(.caption).foregroundStyle(.secondary).textSelection(.enabled) }
                }.listRowBackground(Theme.row)
                if let error { Text(error).foregroundStyle(.red) }
            }
            .themed()
            .navigationTitle("Edit Details")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        Task {
                            do { try await library.edit(track, title: title, artist: artist, album: album); dismiss() }
                            catch { self.error = error.localizedDescription }
                        }
                    }
                }
            }
            .onAppear { title = track.title; artist = track.artist; album = track.album }
        }
    }
}

struct AlbumView: View {
    @Environment(Library.self) private var library
    let album: Library.Album

    var body: some View {
        List {
            VStack(spacing: 8) {
                ArtworkView(name: album.artwork, size: 220, corner: 12)
                Text(album.name).font(.title2.bold()).multilineTextAlignment(.center)
                Text(album.artist).foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
            .listRowSeparator(.hidden)
            PlayShuffleRow(tracks: album.tracks)
            ForEach(album.tracks) { SongRow(track: $0, context: album.tracks) }
        }
        .listStyle(.plain)
        .themed()
        .navigationBarTitleDisplayMode(.inline)
    }
}

struct PlaylistView: View {
    @Environment(Library.self) private var library
    let playlistId: String
    @State private var renaming = false
    @State private var name = ""

    var body: some View {
        if let playlist = library.playlists[playlistId] {
            let tracks = library.tracks(in: playlist).filter(\.isPlayable)
            List {
                PlayShuffleRow(tracks: tracks)
                ForEach(tracks) { SongRow(track: $0, context: tracks, playlist: playlist) }
                    .onMove { from, to in
                        var ids = tracks.map(\.id)
                        ids.move(fromOffsets: from, toOffset: to)
                        // keep songs still downloading on the server where they were (at the end)
                        let pending = playlist.trackIds.filter { !ids.contains($0) }
                        library.attempt { [ids] in try await library.setTracks(ids + pending, of: playlist) }
                    }
                    .onDelete { offsets in
                        let remove = Set(offsets.map { tracks[$0].id })
                        library.attempt { try await library.setTracks(playlist.trackIds.filter { !remove.contains($0) }, of: playlist) }
                    }
                let waiting = library.tracks(in: playlist).filter { !$0.isPlayable }
                if !waiting.isEmpty {
                    Text("\(waiting.count) more on the way or not found (see Settings, Activity)")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .listStyle(.plain)
            .themed()
            .navigationTitle(playlist.name)
            .toolbar {
                EditButton()
                Button { name = playlist.name; renaming = true } label: { Image(systemName: "pencil") }
            }
            .alert("Rename Playlist", isPresented: $renaming) {
                TextField("Name", text: $name)
                Button("Save") { library.attempt { try await library.rename(playlist, to: name) } }
                Button("Cancel", role: .cancel) {}
            }
        } else {
            ContentUnavailableView("Playlist deleted", systemImage: "music.note.list")
        }
    }
}
