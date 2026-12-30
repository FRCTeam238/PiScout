import unittest
from unittest import mock

import cherrypy

import analysis
import server
from tests.test_picklists import EVENT, WithMatches


class PagesTest(WithMatches):
    def test_login_only_goes_back_to_this_website(self):
        for address, path in (
            ("http://piscout.test/team?n=238", "/team?n=238"),
            ("https://evil.test", "/"),
            ("//evil.test/x", "/evil.test/x"),
            ("/\\evil.test", "/evil.test"),
            ("/login", "/"),
            ("", "/"),
        ):
            self.assertEqual(server.localPath(address), path, address)

    def test_names_people_can_read(self):
        self.assertEqual([analysis.pretty(n) for n in ("AutoFuel", "AStop", "L4", "Points")], ["Auto fuel", "A stop", "L4", "Points"])

    def test_teams_nobody_has_scouted_have_no_statistics(self):
        self.load({811: [5, 7, 9]})
        with mock.patch.object(cherrypy, "session", {"event": EVENT, "mode": "Trends"}, create=True), mock.patch.object(server, "datapath", "test.db"):
            with mock.patch.object(server.ScoutServer, "database_exists"):
                scouted, missing = server.ScoutServer().allianceData(["811", "10235"])
        self.assertTrue(scouted["stats"])
        self.assertEqual((missing["team"], missing["stats"], missing["earlier"]), (10235, {}, False))
