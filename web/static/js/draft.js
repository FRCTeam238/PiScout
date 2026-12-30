$(document).ready(function () {
	var page = $('#draft');
	if (!page.length) return;
	var event = page.attr('data-event');
	var draft = page.attr('data-draft'), lists = page.attr('data-lists');
	var state = JSON.parse(page.attr('data-state'));
	var editable = !!page.attr('data-editable');
	var home = page.attr('data-home');
	var sheet = $('#draft-sheet')[0];
	var saving = false, lastHeard = new Date();

	// ---- Tabs. The one that was open stays open when the page reloads

	function open(tab) {
		if (!$('.draft-tabs a[href="' + tab + '"]').is(':visible')) tab = $('.draft-tabs a').first().attr('href');
		$('.draft-tabs li').removeClass('active').has('a[href="' + tab + '"]').addClass('active');
		$('.draft-list').each(function () { this.hidden = '#' + this.id !== tab; });
		$('#board').toggleClass('shown', tab === '#board');
		page.toggleClass('board', tab === '#board');
		try { sessionStorage.setItem('draft-tab', tab); } catch (e) { /* private browsing */ }
	}
	function opened() { return $('.draft-tabs li.active a').attr('href'); }

	$('.draft-tabs').on('click', 'a', function (e) {
		e.preventDefault();
		$('#draft-find').val('');
		open($(this).attr('href'));
		show();
	});
	$('#draft-find').on('input', function () {
		if (this.value) open('#everyone');
		show();
	}).on('keydown', function (e) {
		if (e.key !== 'Enter') return;
		e.preventDefault();
		var team = this.value.trim();
		if (editable && $('#everyone tr[data-team="' + parseInt(team, 10) + '"]:not(.gone)').length) choose(parseInt(team, 10));
	});

	// ---- What the draft looks like now

	function show() {
		var available = {}, search = $('#draft-find').val().trim();
		(state.available || []).forEach(function (team) { available[team] = true; });
		$('.draft-list').each(function () {
			var left = 0, shown = 0, everyone = this.id === 'everyone';
			$(this).find('tr[data-team]').each(function () {
				var team = $(this).attr('data-team'), here = !state.available || available[team];
				var match = here && (!everyone || team.indexOf(search) === 0);
				left += here ? 1 : 0;
				shown += match ? 1 : 0;
				$(this).toggleClass('gone', !match);
				$(this).find('.captain').text(state.captains && state.captains[team] ? 'Captain ' + state.captains[team] : '');
			});
			$(this).find('.table-responsive')[0].hidden = !shown;
			$(this).find('.empty')[0].hidden = !!shown;
			$('.draft-tabs a[href="#' + this.id + '"] small').text(left);
		});
		if (state.alliances) showTurn();
	}

	function showTurn() {
		var choosing = state.choosing, turn = $('#draft-turn');
		turn.toggleClass('ours', state.ourTurn);
		turn.find('strong').text(state.finished ? 'Finished' : 'Alliance ' + choosing[0] + ' to pick');
		turn.find('.now span').text(state.finished ? 'All the picks have been made' : 'Round ' + state.round + ' of ' + state.rounds +
			(choosing.length > 1 ? '. Alliance ' + choosing.slice(1).join(' and ') + ' ran out of time and can pick too' : ''));
		turn.find('.us').text(state.us);
		$('#draft-undo').prop('disabled', !state.last).text(state.last ? 'Undo ' + (state.last[0] === 'skip' ? 'out of time' : state.last[1]) : 'Undo');
		$('#draft-skip').prop('disabled', !state.canSkip);

		var captains = {};
		$.each(state.captains, function (team, number) { captains[number] = team; });
		var board = $('.draft-board').empty();
		state.alliances.forEach(function (alliance) {
			var slots = $('<div>');
			var captain = alliance.captain || captains[alliance.number];
			if (captain) slot(captain, 'first' + (alliance.captain ? '' : ' maybe'), canBeAbsent(captain)).appendTo(slots);
			alliance.picks.forEach(function (team) { slot(team, '', false).appendTo(slots); });
			$('<li>').toggleClass('now', choosing.indexOf(alliance.number) >= 0).append($('<b>').text(alliance.number), slots).appendTo(board);
		});
		var out = [];
		if (state.declined.length) out.push('Declined: ' + state.declined.join(', '));
		if (state.absent.length) out.push('Not here: ' + state.absent.join(', '));
		$('.draft-out').text(out.join('. '));
	}

	function slot(team, kind, button) {
		return $(editable && button ? '<button type="button">' : '<span>').addClass('slot ' + kind).toggleClass('home', String(team) === home)
			.attr('data-team', team).attr('title', kind.indexOf('maybe') >= 0 ? 'Captain unless someone picks them first' : null).text(team);
	}

	// Anyone who isn't on an alliance yet, or the captain who has just been called
	function canBeAbsent(team) {
		if (state.available.indexOf(Number(team)) >= 0 || state.captains[team]) return true;
		return state.alliances.some(function (a) { return a.captain === Number(team) && !a.picks.length && a.number === state.choosing[0]; });
	}

	// ---- Entering what happened

	function choose(team) {
		var actions = $(sheet).find('.actions').empty();
		function add(label, kind, what, alliance) {
			$('<button type="button" class="btn">').addClass(kind).text(label).appendTo(actions).on('click', function () {
				sheet.close();
				save('draftStep', { seen: state.count, what: what, team: team, alliance: alliance || '' });
			});
		}
		if (state.available.indexOf(Number(team)) >= 0) {
			state.choosing.forEach(function (number, i) { add('Alliance ' + number + ' picks ' + team, i ? 'btn-default' : 'btn-primary', 'pick', number); });
			if (!state.finished) add(team + ' declines', 'btn-default', 'decline');
		}
		if (!state.finished && canBeAbsent(team)) add(team + " isn't here", 'btn-default', 'absent');
		$(sheet).find('h2').text('Team ' + team);
		$(sheet).find('a').attr('href', '/team?n=' + team);
		sheet.showModal();
		actions.find('button').first().trigger('focus');
	}

	function save(address, values, done) {
		if (saving) return;
		saving = true;
		$.ajax(address, { method: 'POST', data: $.extend({ event: event }, values), timeout: 10000 }).done(function (reply) {
			saving = false;
			if (reply.problem) alert(reply.problem);
			else if (done) return done();
			else $('#draft-find').val('');
			hear(reply);
		}).fail(function (reply) {
			saving = false;
			if (reply.status === 401) alert('Please log in as an admin to enter picks.');
			else if (reply.status === 400) alert('The ranking can only have team numbers in it.');
			else alert("That might not have been saved. Check your connection, and what the page shows, before entering it again.");
			ask();
		});
	}

	$('#draft').on('click', '.choose', function () { choose($(this).closest('tr').attr('data-team')); });
	$('.draft-board').on('click', 'button', function () { choose($(this).attr('data-team')); });
	$('#draft-undo').on('click', function () { save('draftUndo', { seen: state.count }); });
	$('#draft-skip').on('click', function () { save('draftStep', { seen: state.count, what: 'skip' }); });
	$(sheet).on('click', function (e) { if (e.target === sheet || e.target.value === 'cancel') sheet.close(); });
	$('.draft-setup').on('submit', function (e) {
		e.preventDefault();
		save('draftStart', { teams: this.teams.value, alliances: this.alliances.value, rounds: this.rounds.value, keep: $(this).attr('data-keep') }, function () { location.reload(); });
	});
	$('#draft-restart').on('click', function () {
		var form = $('.draft-setup')[0];
		if (confirm('Clear every pick that has been entered, for everyone?'))
			save('draftStart', { teams: form.teams.value, alliances: form.alliances.value, rounds: form.rounds.value }, function () { location.reload(); });
	});

	// ---- Following along. An answer to an old question can arrive late, so only the newest one counts

	var asked = 0, timer;

	function hear(reply) {
		asked++;
		lastHeard = new Date();
		$('#draft-offline')[0].hidden = true;
		// Different lists or a different setup need new tables
		if (reply.lists !== lists || !draft !== !reply.draft || (reply.state && state.setup !== reply.state.setup)) {
			if (!(sheet && sheet.open) && !$('details[open]').length) location.reload();
			return;
		}
		if (!reply.state) return;
		draft = reply.draft;
		state = reply.state;
		if (sheet && sheet.open) sheet.close(); // its buttons were for the last pick
		show();
	}

	function ask() {
		clearTimeout(timer);
		var question = ++asked;
		$.ajax('draftState', { data: { event: event, draft: draft, lists: lists }, timeout: 8000 }).done(function (reply) {
			if (question === asked && !saving) hear(reply);
		}).fail(function (reply) {
			if (reply.status === 401) return location.reload();
			$('#draft-offline').text('Not connected. This is how it was at ' + lastHeard.toLocaleTimeString() + '.')[0].hidden = false;
		}).always(function () {
			clearTimeout(timer);
			timer = setTimeout(ask, 2000);
		});
	}
	// Phones stop pages while the screen is off
	document.addEventListener('visibilitychange', function () { if (!document.hidden) ask(); });

	var before = null;
	try { before = sessionStorage.getItem('draft-tab'); } catch (e) { /* private browsing */ }
	open(before || $('.draft-tabs a').first().attr('href'));
	show();
	timer = setTimeout(ask, 2000);
});
