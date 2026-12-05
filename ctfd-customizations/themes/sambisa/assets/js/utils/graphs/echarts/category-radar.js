import { _ } from '../../i18n.js';

export function getOption(id, name, solves, challenges) {
    let breakdown = {};

    challenges.forEach(({ category }) => {
        breakdown[category] = 0;
    });

    solves.forEach((solve) => {
        const category = solve.challenge.category;
        const point = solve.challenge.value;
        if (category in breakdown) {
            breakdown[category] += point;
        } else {
            breakdown[category] = point;
        }
    });

    const max = Math.max(...Object.values(breakdown));

    return {
        animation: !window.PVE_EMBED,   // no animation inside the scoreboard panel
        radar: {
            radius: "70%",
            // long two-word category names wrap so they are not cut off at the chart edge
            axisName: { fontSize: 11, formatter: (n) => (n.length > 10 && n.indexOf(" ") > 0 ? n.replace(" ", "\n") : n) },
            indicator: Object.keys(breakdown).map(name => ({ name, max })),
        },
        tooltip: {
            show: true,
        },
        series: [
            {
                name: _('Category breakdown'),
                type: 'radar',
                data: [
                    {
                        value: Object.values(breakdown),
                    }
                ]
            }
        ]
    };

}