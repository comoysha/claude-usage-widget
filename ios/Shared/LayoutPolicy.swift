import Foundation

/// Logical widget family independent of WidgetKit so layout logic is 100% pure and unit-testable.
public enum WidgetFamilyKind: String, CaseIterable, Hashable, Sendable {
    case accessoryCircular
    case systemSmall
    case systemMedium
    case systemLarge
}

/// Visual layout mode selected for a given widget family and item count.
public enum WidgetLayoutMode: String, Hashable, Sendable {
    /// Lock screen 1x1 single ring (max 1).
    case circularSingle
    /// Home screen 2x2 with 1 selected item: large centered hero ring.
    case singleHero
    /// Home screen 2x2 with 2...4 selected items: 2x2 quad grid.
    case grid2x2
    /// Home screen 2x4 with 1...4 selected items: classic single row (battery-widget style).
    case singleRow
    /// Home screen 2x4 with 5...8 selected items: 2x4 eight-slot grid.
    case grid2x4
    /// Home screen 4x4 with 1...6 selected items: spacious grid.
    case spaciousGrid
    /// Home screen 4x4 with 7...12 selected items: 3x4 twelve-slot grid.
    case grid3x4
}

/// Pure layout plan produced by `LayoutPolicy`.
public struct WidgetLayoutPlan<Item: Sendable>: Sendable {
    public let family: WidgetFamilyKind
    public let mode: WidgetLayoutMode
    public let capacity: Int
    public let visibleItems: [Item]
    public let overflowCount: Int
    public let columns: Int
    public let rows: Int

    public init(
        family: WidgetFamilyKind,
        mode: WidgetLayoutMode,
        capacity: Int,
        visibleItems: [Item],
        overflowCount: Int,
        columns: Int,
        rows: Int
    ) {
        self.family = family
        self.mode = mode
        self.capacity = capacity
        self.visibleItems = visibleItems
        self.overflowCount = overflowCount
        self.columns = columns
        self.rows = rows
    }

    public var hasOverflow: Bool {
        overflowCount > 0
    }
}

extension WidgetLayoutPlan: Equatable where Item: Equatable {}

/// Pure capacity and layout calculation for the 4 supported widget sizes.
public enum LayoutPolicy {
    public static func capacity(for family: WidgetFamilyKind) -> Int {
        switch family {
        case .accessoryCircular:
            return 1
        case .systemSmall:
            return 4
        case .systemMedium:
            return 8
        case .systemLarge:
            return 12
        }
    }

    public static func plan<Item: Sendable>(
        for family: WidgetFamilyKind,
        items: [Item]
    ) -> WidgetLayoutPlan<Item> {
        let cap = capacity(for: family)
        let visible = Array(items.prefix(cap))
        let overflow = max(0, items.count - cap)
        let count = visible.count

        let mode: WidgetLayoutMode
        let columns: Int
        let rows: Int

        switch family {
        case .accessoryCircular:
            mode = .circularSingle
            columns = 1
            rows = 1

        case .systemSmall:
            if count <= 1 {
                mode = .singleHero
                columns = 1
                rows = 1
            } else {
                mode = .grid2x2
                columns = 2
                rows = 2
            }

        case .systemMedium:
            if count <= 4 {
                mode = .singleRow
                columns = max(1, count)
                rows = 1
            } else {
                mode = .grid2x4
                columns = 4
                rows = 2
            }

        case .systemLarge:
            if count <= 6 {
                mode = .spaciousGrid
                columns = min(3, max(1, count))
                rows = count <= 3 ? 1 : 2
            } else {
                mode = .grid3x4
                columns = 4
                rows = 3
            }
        }

        return WidgetLayoutPlan(
            family: family,
            mode: mode,
            capacity: cap,
            visibleItems: visible,
            overflowCount: overflow,
            columns: columns,
            rows: rows
        )
    }
}
