import SwiftUI
#if canImport(WidgetKit)
import WidgetKit
#endif

/// Pure SwiftUI vector concentric dual-ring component matching the desktop design spec:
/// - Outer ring: `usedPct` (0...100), colored by `PaceLevel` (green/orange/red/gray), clockwise from 12 o'clock.
///   Draws a 12-o'clock origin dot when `usedPct == 0` to indicate online status.
/// - Inner ring: `timePct` (0...100), always neutral gray (`#8E8E93`), clearly separated from the outer ring.
/// - Center label: desktop code (`C5h`, `K30d`, `AC5h`, `AC7d`), compactly scaled for 4-character codes.
/// - Supports light/dark mode and iOS 18 `widgetRenderingMode == .accented`.
public struct ConcentricRingView: View {
    public let code: String
    public let usedPct: Double?
    public let timePct: Double?
    public let paceLevel: PaceLevel
    public let size: CGFloat
    public let outerLineWidth: CGFloat?
    public let innerLineWidth: CGFloat?
    public let ringGap: CGFloat?

    @Environment(\.colorScheme) private var colorScheme
    #if canImport(WidgetKit)
    @Environment(\.widgetRenderingMode) private var widgetRenderingMode
    #endif

    public init(
        code: String,
        usedPct: Double?,
        timePct: Double?,
        paceLevel: PaceLevel? = nil,
        size: CGFloat = 54,
        outerLineWidth: CGFloat? = nil,
        innerLineWidth: CGFloat? = nil,
        ringGap: CGFloat? = nil
    ) {
        self.code = code
        self.usedPct = usedPct
        self.timePct = timePct
        self.paceLevel = paceLevel ?? PaceLevel.compute(usedPct: usedPct, timePct: timePct)
        self.size = size
        self.outerLineWidth = outerLineWidth
        self.innerLineWidth = innerLineWidth
        self.ringGap = ringGap
    }

    public init(
        item: UsageItem,
        size: CGFloat = 54,
        outerLineWidth: CGFloat? = nil,
        innerLineWidth: CGFloat? = nil,
        ringGap: CGFloat? = nil
    ) {
        self.init(
            code: item.code,
            usedPct: item.usedPct,
            timePct: item.timePct,
            paceLevel: item.resolvedPaceLevel,
            size: size,
            outerLineWidth: outerLineWidth,
            innerLineWidth: innerLineWidth,
            ringGap: ringGap
        )
    }

    private var resolvedOuterWidth: CGFloat {
        outerLineWidth ?? max(3.5, (size * 0.105).rounded(.toNearestOrAwayFromZero))
    }

    private var resolvedInnerWidth: CGFloat {
        innerLineWidth ?? max(2.5, (size * 0.068).rounded(.toNearestOrAwayFromZero))
    }

    private var resolvedGap: CGFloat {
        ringGap ?? max(2.2, size * 0.052)
    }

    private var outerDiameter: CGFloat {
        max(1, size - resolvedOuterWidth)
    }

    private var innerDiameter: CGFloat {
        let inset = (resolvedOuterWidth / 2) + resolvedGap + (resolvedInnerWidth / 2)
        return max(1, outerDiameter - inset * 2)
    }

    private var clampedUsedFraction: CGFloat? {
        guard let usedPct else { return nil }
        return CGFloat(min(100.0, max(0.0, usedPct)) / 100.0)
    }

    private var clampedTimeFraction: CGFloat? {
        guard let timePct else { return nil }
        return CGFloat(min(100.0, max(0.0, timePct)) / 100.0)
    }

    private var isAccentedRendering: Bool {
        #if canImport(WidgetKit)
        return widgetRenderingMode == .accented
        #else
        return false
        #endif
    }

    private var trackColor: Color {
        if isAccentedRendering {
            return Color.primary.opacity(0.18)
        }
        return colorScheme == .dark
            ? Color.white.opacity(0.14)
            : Color.black.opacity(0.09)
    }

    private var innerRingColor: Color {
        if isAccentedRendering {
            return Color.primary.opacity(0.55)
        }
        return PaceLevel.unknown.color
    }

    private var outerRingColor: Color {
        if isAccentedRendering {
            return Color.accentColor
        }
        return paceLevel.color
    }

    private var isFourCharCode: Bool {
        code.count >= 4
    }

    private var codeFontSize: CGFloat {
        let ratio: CGFloat = isFourCharCode ? 0.215 : 0.245
        return max(8.5, size * ratio)
    }

    private var centerTextMaxWidth: CGFloat {
        max(10, innerDiameter - resolvedInnerWidth - 4)
    }

    public var body: some View {
        ZStack {
            // Outer track (usage %)
            Circle()
                .stroke(trackColor, lineWidth: resolvedOuterWidth)
                .frame(width: outerDiameter, height: outerDiameter)

            // Outer active arc or 0% online origin dot at 12 o'clock
            if let usedFraction = clampedUsedFraction {
                if usedFraction <= 0.0001 {
                    Circle()
                        .fill(outerRingColor)
                        .frame(width: resolvedOuterWidth, height: resolvedOuterWidth)
                        .offset(y: -outerDiameter / 2)
                        .modifier(WidgetAccentableModifier(enabled: isAccentedRendering))
                } else {
                    Circle()
                        .trim(from: 0, to: usedFraction)
                        .stroke(
                            outerRingColor,
                            style: StrokeStyle(
                                lineWidth: resolvedOuterWidth,
                                lineCap: .round
                            )
                        )
                        .rotationEffect(.degrees(-90))
                        .frame(width: outerDiameter, height: outerDiameter)
                        .modifier(WidgetAccentableModifier(enabled: isAccentedRendering))
                }
            }

            // Inner track (time %)
            Circle()
                .stroke(trackColor.opacity(0.85), lineWidth: resolvedInnerWidth)
                .frame(width: innerDiameter, height: innerDiameter)

            // Inner active arc (always neutral gray #8E8E93)
            if let timeFraction = clampedTimeFraction, timeFraction > 0.0001 {
                Circle()
                    .trim(from: 0, to: timeFraction)
                    .stroke(
                        innerRingColor,
                        style: StrokeStyle(
                            lineWidth: resolvedInnerWidth,
                            lineCap: .round
                        )
                    )
                    .rotationEffect(.degrees(-90))
                    .frame(width: innerDiameter, height: innerDiameter)
            }

            // Center desktop code label
            Text(code)
                .font(.system(size: codeFontSize, weight: .semibold, design: .rounded))
                .kerning(isFourCharCode ? -0.4 : 0)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
                .foregroundStyle(.primary)
                .frame(maxWidth: centerTextMaxWidth)
                .modifier(WidgetAccentableModifier(enabled: isAccentedRendering))
        }
        .frame(width: size, height: size)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilitySummary)
    }

    private var accessibilitySummary: String {
        let usedText = usedPct.map { "用量 \(Int($0.rounded()))%" } ?? "用量无数据"
        let timeText = timePct.map { "时间 \(Int($0.rounded()))%" } ?? "时间无数据"
        return "\(code)，\(usedText)，\(timeText)"
    }
}

private struct WidgetAccentableModifier: ViewModifier {
    let enabled: Bool

    func body(content: Content) -> some View {
        #if canImport(WidgetKit)
        if enabled {
            content.widgetAccentable()
        } else {
            content
        }
        #else
        content
        #endif
    }
}

#Preview("Concentric Rings") {
    HStack(spacing: 16) {
        ConcentricRingView(code: "C5h", usedPct: 0, timePct: 18, paceLevel: .ok, size: 56)
        ConcentricRingView(code: "X7d", usedPct: 39, timePct: 45, paceLevel: .ok, size: 56)
        ConcentricRingView(code: "K30d", usedPct: 68, timePct: 58, paceLevel: .ahead, size: 56)
        ConcentricRingView(code: "AC7d", usedPct: 86, timePct: 50, paceLevel: .hot, size: 56)
    }
    .padding()
}
