// The line chart on the team and compare teams pages. data-chart has the matches and data-lines the lines to draw.
(function () {
	// Picked so that neighbors can be told apart by people who are color-blind. The order matters.
	var COLORS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17'];

	AmCharts.ready(function () {
		var box = document.getElementById('chartdiv');
		if (!box) return;
		var chart = new AmCharts.AmSerialChart();
		chart.dataProvider = JSON.parse(box.getAttribute('data-chart'));
		chart.categoryField = 'match';
		chart.fontFamily = 'system-ui, "Segoe UI", sans-serif';
		chart.fontSize = 12;
		chart.color = '#595959';
		chart.creditsPosition = 'bottom-right';

		chart.categoryAxis.gridAlpha = 0;
		chart.categoryAxis.axisColor = '#c2c2c2';
		chart.categoryAxis.title = box.getAttribute('data-title');
		chart.categoryAxis.titleBold = false;

		var values = new AmCharts.ValueAxis();
		values.axisAlpha = 0;
		values.gridColor = '#000000';
		values.gridAlpha = 0.1;
		chart.addValueAxis(values);

		JSON.parse(box.getAttribute('data-lines')).forEach(function (line) {
			var graph = new AmCharts.AmGraph();
			graph.title = line.title;
			graph.valueField = line.field;
			graph.type = 'line';
			graph.lineColor = COLORS[line.color % COLORS.length];
			graph.lineThickness = 2;
			graph.dashLength = line.dashed ? 5 : 0;
			graph.bullet = line.dashed ? 'square' : 'round';
			graph.bulletSize = 8;
			graph.bulletBorderColor = '#FFFFFF';
			graph.bulletBorderAlpha = 1;
			graph.bulletBorderThickness = 2;
			graph.balloonText = line.title + ': <b>[[value]]</b>';
			chart.addGraph(graph);
		});

		chart.balloon.color = '#1a1a1a';
		chart.balloon.fillColor = '#ffffff';
		chart.balloon.fillAlpha = 1;
		chart.balloon.borderThickness = 2;

		var cursor = new AmCharts.ChartCursor();
		cursor.cursorColor = '#595959';
		cursor.cursorPosition = 'mouse';
		cursor.zoomable = false;
		chart.addChartCursor(cursor);

		var legend = new AmCharts.AmLegend();
		legend.useGraphSettings = true;
		legend.color = '#1a1a1a';
		legend.valueText = '';
		legend.valueWidth = 0;
		chart.addLegend(legend);
		chart.write('chartdiv');
	});
})();
