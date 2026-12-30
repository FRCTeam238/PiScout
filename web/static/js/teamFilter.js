// The team box on the matches page: shows only that team's matches
$(document).ready(function () {
	var box = $('#teamNumberFilter');

	function filter() {
		var team = box.val().trim();
		var rows = $('#matches > tbody > tr');
		rows.find('td.team').removeClass('found');
		rows.each(function () {
			var cells = $(this).find('td.team').filter(function () { return $(this).text().trim() === team; });
			if (!cells.hasClass('us')) cells.addClass('found');
			$(this).toggleClass('hidden', team !== '' && !cells.length);
		});
		var none = team !== '' && !rows.not('.hidden').length;
		$('#noMatches').toggleClass('hidden', !none);
		$('#matches').parent().toggleClass('hidden', none);
	}

	box.on('input', filter);
	$('#teamFilter').on('submit', function (event) { event.preventDefault(); });
	$('#teamFilter button[data-team]').on('click', function () {
		box.val($(this).attr('data-team'));
		filter();
	});
	filter();
});
