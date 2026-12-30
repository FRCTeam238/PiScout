// Used on every page
$(document).ready(function () {
	// Mark the page we're on in the menu. A link that fits the whole address, such as matches?n=238, wins over matches
	var here = location.pathname === '/' ? '/index' : location.pathname;
	var links = $('#top_menu .navbar-nav a[href]').filter(function () { return this.getAttribute('href') !== '#' && this.pathname === here; });
	var exact = links.filter(function () { return this.search === location.search; });
	(exact.length ? exact : links.not('[href*="?"]')).parents('li').addClass('active');

	// Show another event or other numbers as soon as they're chosen
	$('#showing select').on('change', function () { this.form.submit(); });

	// Tables that sort: data-sort is the column to start with and 1 for highest first. Numbers sort best first.
	$('table[data-sort]').each(function () {
		var headers = {};
		$(this).find('thead th').each(function (i) { if ($(this).hasClass('low-first')) headers[i] = { sortInitialOrder: 'asc' }; });
		var start = $(this).attr('data-sort');
		$(this).tablesorter({ sortList: start ? [start.split(',').map(Number)] : [], sortInitialOrder: 'desc', headers: headers });
	});
});
