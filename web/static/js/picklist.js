$(document).ready(function () {
	var list = $('#picklist');
	if (!list.length) return;
	var id = list.data('id');
	var updated = String(list.attr('data-updated'));
	var busy = 0; // changes being saved, or a drag in progress

	// The other teams can be sorted by any statistic, best first. The drop hint stays at the bottom.
	var others = $('table.unranked');
	var teamColumn = others.find('thead th').filter(function () { return $(this).text().trim() === 'Team'; }).index();
	var headers = {};
	headers[teamColumn] = { sortInitialOrder: 'asc' };
	others.tablesorter({ sortInitialOrder: 'desc', headers: headers }).on('sortEnd', function () {
		$(this).children('tbody').append($(this).find('tbody > .placeholder'));
	});
	if (list.attr('data-editable')) edit();

	// Show other people's changes, but not while this person is in the middle of one
	setInterval(function () {
		if (busy || $('#picklist input:focus').length) return;
		$.get('picklistUpdated', { id: id }).done(function (now) {
			if (!busy && !$('#picklist input:focus').length && now !== updated) location.reload();
		});
	}, 10000);

	function save(page, values, done) {
		busy++;
		$.post(page, $.extend({ id: id }, values)).done(function (reply) {
			var othersChanged = reply.before !== updated;
			updated = reply.after;
			busy--;
			if (done) done();
			else if (othersChanged && !busy) location.reload();
		}).fail(function (reply) {
			busy--;
			alert(reply.status === 401 ? 'Please log in as an admin to edit picklists.' : "That change wasn't saved. Check your connection.");
			location.reload();
		});
	}

	function saveMove(row) {
		save('picklistMove', {
			team: row.data('team'),
			status: row.closest('tbody').data('status'),
			before: row.nextAll('tr[data-team]').first().data('team') || ''
		});
		count();
	}

	function count() {
		$('tbody[data-status]').each(function () {
			$(this).closest('.table-responsive').prev('h3').find('small').text($(this).children('tr[data-team]').length);
		});
	}

	function edit() {
		$('tbody[data-status]').sortable({
			items: '> tr[data-team]',
			handle: '.handle',
			connectWith: 'tbody[data-status]',
			helper: function (event, row) {
				// Cells lose their width while a row is dragged
				row.children().each(function () { $(this).width($(this).width()); });
				return row;
			},
			start: function () { busy++; },
			stop: function (event, ui) {
				busy--;
				// Only ranked lists have an order to save
				if ($(this).data('status') !== '' || ui.item.closest('tbody').data('status') !== '') {
					redraw(ui.item);
					saveMove(ui.item);
				}
			}
		});

		$('#picklist').on('click', 'button[data-to]', function () {
			var row = $(this).closest('tr');
			var target = $('tbody[data-status="' + $(this).data('to') + '"]');
			if (target.data('status') === '') target.prepend(row);
			else row.insertBefore(target.children('.placeholder'));
			redraw(row);
			saveMove(row);
		});

		$('#picklist').on('change', '.note input', function () {
			save('picklistNote', { team: $(this).closest('tr').data('team'), note: $(this).val() });
		});

		$('#weights').on('submit', function (event) {
			event.preventDefault();
			var values = {};
			$(this).find('input').each(function () { if ($(this).val()) values[this.name] = $(this).val(); });
			save('picklistWeights', values, function () { location.reload(); });
		});

		$('#rename').on('click', function () {
			var name = prompt('New name for this list');
			if (name) save('picklistRename', { name: name }, function () { location.reload(); });
		});

		$('#delete').on('click', function () {
			if (confirm('Delete this list, with its order and notes?')) save('picklistDelete', {}, function () { location = 'picklist'; });
		});
	}

	// Ranked lists have a number column that the other teams don't
	function redraw(row) {
		var ranked = row.closest('tbody').data('status') !== '';
		var cell = row.children('.rank');
		if (ranked && !cell.length) $('<td class="rank"></td>').insertAfter(row.children('.picklist-buttons'));
		if (!ranked) cell.remove();
		// The sorter keeps its own copy of the rows, so tell it about teams leaving as well as arriving
		others.trigger('update');
	}
});
