// Charts for the analysis pages, drawn as plain SVG so they work without internet.
// Everything that comes from the data goes in with textContent, never as HTML.
(function () {
	"use strict";
	var NS = "http://www.w3.org/2000/svg";

	function el(name, attrs, parent, text) {
		var node = document.createElementNS(NS, name);
		for (var key in attrs) node.setAttribute(key, attrs[key]);
		if (text !== undefined) node.textContent = text;
		if (parent) parent.appendChild(node);
		return node;
	}

	function fmt(value) {
		return String(Number(value.toFixed(2)));
	}

	function clamp(value, low, high) {
		return Math.max(low, Math.min(high, value));
	}

	// Round numbers from just below lo to just above hi, about count of them
	function niceTicks(lo, hi, count) {
		var span = hi - lo || Math.abs(hi) || 1;
		var raw = span / count;
		var magnitude = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10));
		var step = 10 * magnitude;
		[1, 2, 2.5, 5].forEach(function (m) {
			if (raw <= m * magnitude && m * magnitude < step) step = m * magnitude;
		});
		var ticks = [];
		var value = Math.floor(lo / step + 1e-9) * step;
		do {
			ticks.push(Number(value.toFixed(10)));
			value += step;
		} while (ticks[ticks.length - 1] < hi - step * 1e-9);
		return ticks;
	}

	// One tooltip for a chart. It stays where it is so a link inside it can be clicked.
	function Tip(box) {
		var node = document.createElement("div");
		node.className = "chart-tip";
		node.setAttribute("role", "status");
		box.appendChild(node);
		var timer = null;
		var tip = {
			node: node,
			// lines: [[value, text]...]. link: optional [text, address] for the heading
			show: function (x, y, heading, lines, link) {
				clearTimeout(timer);
				node.textContent = "";
				var title = document.createElement("div");
				title.className = "chart-tip-title";
				if (link) {
					var a = document.createElement("a");
					a.href = link;
					a.textContent = heading;
					title.appendChild(a);
				} else {
					title.textContent = heading;
				}
				node.appendChild(title);
				lines.forEach(function (line) {
					var row = document.createElement("div");
					var value = document.createElement("strong");
					value.textContent = line[0];
					row.appendChild(value);
					row.appendChild(document.createTextNode(" " + line[1]));
					node.appendChild(row);
				});
				node.style.display = "block";
				var w = node.offsetWidth, h = node.offsetHeight, width = box.clientWidth;
				node.style.left = clamp(x + 12, 0, Math.max(0, width - w)) + "px";
				node.style.top = (y - h - 10 >= 0 ? y - h - 10 : y + 14) + "px";
			},
			hide: function () {
				clearTimeout(timer);
				node.style.display = "none";
			},
			hideSoon: function () {
				clearTimeout(timer);
				timer = setTimeout(tip.hide, 300);
			},
		};
		node.addEventListener("pointerenter", function () {
			clearTimeout(timer);
		});
		node.addEventListener("pointerleave", function (e) {
			if (e.pointerType === "mouse") tip.hideSoon();
		});
		// A tap anywhere else puts it away
		document.addEventListener("pointerdown", function (e) {
			if (!box.contains(e.target)) tip.hide();
		});
		return tip;
	}

	// Calls draw(width) now and whenever the width changes, but not for the height changes phones make while scrolling
	function responsive(box, draw) {
		var width = 0;
		function run() {
			var now = box.clientWidth;
			if (now !== width) {
				width = now;
				draw(now);
			}
		}
		run();
		window.addEventListener("resize", run);
		return function () {
			width = 0;
			run();
		};
	}

	function makeSvg(box, width, height, label) {
		var old = box.querySelector("svg");
		if (old) box.removeChild(old);
		var svg = el("svg", { width: width, height: height, viewBox: "0 0 " + width + " " + height, role: "group", "aria-label": label });
		box.insertBefore(svg, box.firstChild);
		return svg;
	}

	// ------------------------------------------------------------ Consistency

	var SORTS = {
		median: function (r) { return -r.median; },
		average: function (r) { return -r.average; },
		best: function (r) { return -r.best; },
		worst: function (r) { return -r.worst; },
		recent: function (r) { return -r.recent; },
		consistent: function (r) { return r.width; },
	};

	function consistency(box) {
		var data = JSON.parse(box.getAttribute("data-chart"));
		var picker = document.getElementById("sort");
		var tip = Tip(box);
		var LABEL = 52, RIGHT = 14, TOP = 24, ROW = 26;
		var redraw;

		function draw(width) {
			var key = SORTS[picker.value];
			var rows = data.rows.slice().sort(function (a, b) {
				return key(a) - key(b) || b.team - a.team;
			});
			var axisBottom = rows.length > 20;
			var height = TOP + rows.length * ROW + (axisBottom ? 22 : 6);
			var svg = makeSvg(box, width, height, "Spread of " + data.label + " for each team");
			var lo = Math.min(0, Math.min.apply(null, rows.map(function (r) { return r.worst; })));
			var hi = Math.max.apply(null, rows.map(function (r) { return r.best; }));
			var ticks = niceTicks(lo, hi, clamp(Math.floor((width - LABEL - RIGHT) / 70), 2, 8));
			lo = ticks[0];
			hi = ticks[ticks.length - 1];
			function x(value) {
				return LABEL + ((value - lo) / (hi - lo)) * (width - LABEL - RIGHT);
			}

			var bottom = TOP + rows.length * ROW;
			ticks.forEach(function (t) {
				el("line", { x1: x(t), x2: x(t), y1: TOP - 4, y2: bottom, class: "grid" }, svg);
				el("text", { x: x(t), y: TOP - 9, "text-anchor": "middle", class: "axis" }, svg, fmt(t));
				if (axisBottom) el("text", { x: x(t), y: bottom + 15, "text-anchor": "middle", class: "axis" }, svg, fmt(t));
			});
			el("line", { x1: x(lo), x2: x(lo), y1: TOP - 4, y2: bottom, class: "baseline" }, svg);

			rows.forEach(function (r, i) {
				var mid = TOP + i * ROW + ROW / 2;
				var g = el("g", { class: "row", tabindex: 0, "aria-label": "Team " + r.team + ", median " + fmt(r.median) }, svg);
				var hit = el("rect", { x: 0, y: TOP + i * ROW, width: width, height: ROW, class: "hit" }, g);
				el("line", { x1: x(r.worst), x2: x(r.best), y1: mid, y2: mid, class: "c-range" }, g);
				el("rect", { x: x(r.low), y: mid - 5, width: Math.max(x(r.high) - x(r.low), 3), height: 10, rx: 3, class: "c-half" }, g);
				el("line", { x1: x(r.median), x2: x(r.median), y1: mid - 8, y2: mid + 8, class: "c-median" }, g);
				el("circle", { cx: x(r.recent), cy: mid, r: 5, class: "c-recent" }, g);
				var link = el("a", { href: "team?n=" + r.team }, g);
				el("text", { x: LABEL - 8, y: mid + 4, "text-anchor": "end", class: "team" }, link, r.team);

				function show() {
					[].forEach.call(svg.querySelectorAll(".row.on"), function (n) { n.setAttribute("class", "row"); });
					g.setAttribute("class", "row on");
					tip.show(Math.min(x(r.median), width - 150), mid, "Team " + r.team, [
						[fmt(r.median), "median"],
						[fmt(r.low) + " to " + fmt(r.high), "middle half of matches"],
						[fmt(r.worst) + " to " + fmt(r.best), "worst to best"],
						[fmt(r.average), "average"],
						[fmt(r.recent), "average of last " + data.recent + " matches"],
						[r.matches, "matches"],
					]);
				}
				g.addEventListener("pointermove", show);
				g.addEventListener("pointerdown", show);
				g.addEventListener("focus", show);
				g.addEventListener("pointerleave", function (e) {
					if (e.pointerType === "mouse") {
						g.setAttribute("class", "row");
						tip.hideSoon();
					}
				});
			});
		}

		redraw = responsive(box, draw);
		picker.addEventListener("change", function () {
			tip.hide();
			redraw();
		});
	}

	// ------------------------------------------------------------ Scatter

	function scatter(box) {
		var data = JSON.parse(box.getAttribute("data-chart"));
		var input = document.getElementById("highlight");
		var tip = Tip(box);
		var M = { top: 22, right: 16, bottom: 46, left: 52 };
		var redraw;

		function wanted() {
			var found = {};
			(input.value.match(/\d+/g) || []).forEach(function (n) { found[Number(n)] = true; });
			return found;
		}

		function draw(width) {
			var marked = wanted();
			var height = clamp(Math.round(width * 0.75), 320, 560);
			var svg = makeSvg(box, width, height, data.y + " against " + data.x + " for each team");
			var left = M.left, right = width - M.right, top = M.top, bottom = height - M.bottom;

			function axis(values) {
				var lo = Math.min.apply(null, values), hi = Math.max.apply(null, values);
				var ticks = niceTicks(lo, hi, 6);
				return ticks;
			}
			var xt = axis(data.rows.map(function (r) { return r.x; }));
			var yt = axis(data.rows.map(function (r) { return r.y; }));
			var xlo = xt[0], xhi = xt[xt.length - 1], ylo = yt[0], yhi = yt[yt.length - 1];
			if (xhi === xlo) { xlo -= 1; xhi += 1; }
			if (yhi === ylo) { ylo -= 1; yhi += 1; }
			function sx(v) { return left + ((v - xlo) / (xhi - xlo)) * (right - left); }
			function sy(v) { return bottom - ((v - ylo) / (yhi - ylo)) * (bottom - top); }

			xt.forEach(function (t) {
				el("line", { x1: sx(t), x2: sx(t), y1: top, y2: bottom, class: "grid" }, svg);
				el("text", { x: sx(t), y: bottom + 16, "text-anchor": "middle", class: "axis" }, svg, fmt(t));
			});
			yt.forEach(function (t) {
				el("line", { x1: left, x2: right, y1: sy(t), y2: sy(t), class: "grid" }, svg);
				el("text", { x: left - 6, y: sy(t) + 4, "text-anchor": "end", class: "axis" }, svg, fmt(t));
			});
			el("line", { x1: left, x2: right, y1: bottom, y2: bottom, class: "baseline" }, svg);
			el("line", { x1: left, x2: left, y1: top, y2: bottom, class: "baseline" }, svg);
			el("text", { x: (left + right) / 2, y: height - 8, "text-anchor": "middle", class: "axis-title" }, svg, data.x);
			el("text", { x: 12, y: (top + bottom) / 2, "text-anchor": "middle", class: "axis-title", transform: "rotate(-90 12 " + (top + bottom) / 2 + ")" }, svg, data.y);

			// Median lines, under the dots
			var mx = data.medians.x, my = data.medians.y;
			if (mx >= xlo && mx <= xhi) {
				el("line", { x1: sx(mx), x2: sx(mx), y1: top, y2: bottom, class: "median-line" }, svg);
				el("text", { x: sx(mx), y: top - 7, "text-anchor": "middle", class: "axis halo" }, svg, "median " + fmt(mx));
			}
			if (my >= ylo && my <= yhi) {
				el("line", { x1: left, x2: right, y1: sy(my), y2: sy(my), class: "median-line" }, svg);
				el("text", { x: right - 2, y: sy(my) - 5, "text-anchor": "end", class: "axis halo" }, svg, "median " + fmt(my));
			}

			var dots = data.rows.map(function (r) {
				return { r: r, px: sx(r.x), py: sy(r.y), hot: !!marked[r.team] };
			});
			dots.sort(function (a, b) { return a.hot - b.hot; }); // highlighted ones end up on top
			dots.forEach(function (d) {
				d.node = el("circle", { cx: d.px, cy: d.py, r: d.hot ? 7.5 : 5, class: d.hot ? "dot hot" : "dot" }, svg);
			});

			// Labels go to the dots furthest from the middle first, wherever they fit without covering another label or dot
			var cx = sx(mx), cy = sy(my);
			var order = dots.slice().sort(function (a, b) {
				function far(d) { return Math.pow(d.px - cx, 2) + Math.pow(d.py - cy, 2); }
				return (b.hot - a.hot) || far(b) - far(a);
			});
			var placed = [], count = 0;
			function overlaps(a, b) {
				return a.x < b.x + b.w + 2 && b.x < a.x + a.w + 2 && a.y < b.y + b.h + 2 && b.y < a.y + a.h + 2;
			}
			order.forEach(function (d) {
				if (!d.hot && count >= 25) return;
				var w = String(d.r.team).length * 6.6, h = 12, gap = d.hot ? 10 : 7;
				var spots = [
					{ x: d.px + gap, y: d.py - h / 2 },
					{ x: d.px - gap - w, y: d.py - h / 2 },
					{ x: d.px - w / 2, y: d.py - gap - h },
					{ x: d.px - w / 2, y: d.py + gap },
				];
				var pick = null;
				for (var i = 0; i < spots.length && !pick; i++) {
					var s = { x: spots[i].x, y: spots[i].y, w: w, h: h };
					var inside = s.x >= left && s.x + w <= right + M.right - 2 && s.y >= top - 4 && s.y + h <= bottom;
					var clear = !placed.some(function (p) { return overlaps(s, p); }) &&
						!dots.some(function (o) { return o !== d && overlaps(s, { x: o.px - 5, y: o.py - 5, w: 10, h: 10 }); });
					if (inside && clear) pick = s;
				}
				if (!pick && d.hot) pick = { x: spots[0].x, y: spots[0].y, w: w, h: h };
				if (!pick) return;
				placed.push(pick);
				count++;
				el("text", { x: pick.x, y: pick.y + h - 2, class: d.hot ? "dot-label hot" : "dot-label" }, svg, d.r.team);
			});

			// The nearest dot gets the tooltip, so nobody has to hit a small dot exactly
			var ring = el("circle", { r: 10, class: "ring", display: "none" }, svg);
			var cover = el("rect", { x: 0, y: 0, width: width, height: height, fill: "transparent" }, svg);
			function nearest(e) {
				var box = svg.getBoundingClientRect();
				var px = e.clientX - box.left, py = e.clientY - box.top;
				var best = null, bestDistance = (e.pointerType === "mouse" ? 22 : 30) * (e.pointerType === "mouse" ? 22 : 30);
				dots.forEach(function (d) {
					var distance = Math.pow(d.px - px, 2) + Math.pow(d.py - py, 2);
					if (distance < bestDistance) {
						best = d;
						bestDistance = distance;
					}
				});
				return best;
			}
			function show(e) {
				var d = nearest(e);
				if (!d) {
					ring.setAttribute("display", "none");
					if (e.pointerType === "mouse") tip.hideSoon();
					return;
				}
				ring.setAttribute("cx", d.px);
				ring.setAttribute("cy", d.py);
				ring.setAttribute("display", "inline");
				tip.show(d.px, d.py, "Team " + d.r.team, [
					[fmt(d.r.x), data.x],
					[fmt(d.r.y), data.y],
				], "team?n=" + d.r.team);
			}
			cover.addEventListener("pointermove", show);
			cover.addEventListener("pointerdown", show);
			cover.addEventListener("pointerleave", function (e) {
				if (e.pointerType === "mouse") tip.hideSoon();
			});

			[].forEach.call(document.querySelectorAll("#scatter-table tbody tr"), function (row) {
				row.className = marked[row.getAttribute("data-team")] ? "hl" : "";
			});
		}

		redraw = responsive(box, draw);
		input.addEventListener("input", function () {
			tip.hide();
			redraw();
		});
	}

	document.addEventListener("DOMContentLoaded", function () {
		var box = document.getElementById("consistency-chart");
		if (box) consistency(box);
		box = document.getElementById("scatter-chart");
		if (box) scatter(box);
	});
})();
