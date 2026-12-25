/// Which song comes next, apart from the player so it can be tested without a phone (tests/QueueOrderTests.swift).
enum QueueOrder {
    /// The place after `index` in a queue of `count`; at the end, the first when going round, else nil.
    static func next(after index: Int, count: Int, wrap: Bool) -> Int? {
        if index + 1 < count { return index + 1 }
        return wrap && count > 0 ? 0 : nil
    }

    /// All the songs in a random order, `first` (when it's one of them) at the start.
    static func shuffled<T: Equatable>(_ songs: [T], first: T?) -> [T] {
        guard let first, songs.contains(first) else { return songs.shuffled() }
        return [first] + songs.filter { $0 != first }.shuffled()
    }
}
