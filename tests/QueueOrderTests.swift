// Run by CI before the build: swiftc -parse-as-library MusicHub/Core/QueueOrder.swift tests/QueueOrderTests.swift -o /tmp/queue-tests && /tmp/queue-tests
@main
struct QueueOrderTests {
    static func main() {
        precondition(QueueOrder.next(after: 0, count: 3, wrap: false) == 1)
        precondition(QueueOrder.next(after: 2, count: 3, wrap: false) == nil, "stops at the end")
        precondition(QueueOrder.next(after: 2, count: 3, wrap: true) == 0, "goes round")
        precondition(QueueOrder.next(after: 0, count: 1, wrap: true) == 0)
        precondition(QueueOrder.next(after: 0, count: 0, wrap: true) == nil, "empty queue")
        let songs = Array(1...50)
        let mixed = QueueOrder.shuffled(songs, first: 7)
        precondition(mixed.first == 7 && mixed.sorted() == songs, "starts on the song picked, every song once")
        precondition(QueueOrder.shuffled(songs, first: 99).sorted() == songs, "a song not in the list isn't added")
        precondition(QueueOrder.shuffled(songs, first: nil).sorted() == songs)
        print("queue tests passed")
    }
}
