"""private.ini, which holds the passwords and keys"""
import contextlib
import io
import os
import re
import shutil
import unittest
from unittest import mock

import cherrypy

import server
import serverinfo
import tba
from tests.test_import import EVENT
from tests.test_offline import InFolder, reply


class PrivateTest(InFolder):
    def read(self, text, encoding="utf-8"):
        with open("private.ini", "w", encoding=encoding) as file:
            file.write(text)
        return serverinfo.read("private.ini")

    def test_filled_in(self):
        found, problem = self.read("[piscout]\nAUTH = 100% #1; ok\nADMIN = two\n", "utf-8-sig")
        self.assertEqual((found["auth"], found["admin"], problem), ("100% #1; ok", "two", ""))

    def test_problems(self):
        self.assertIn("no private.ini", serverinfo.read("private.ini")[1])
        self.assertIn("for ADMIN", self.read("[piscout]\nAUTH = one\nADMIN =  \n")[1])
        self.assertIn("for AUTH and ADMIN", self.read("[piscout]\n")[1])
        for text in ("AUTH = one", "", "[other]\nAUTH = one"):
            self.assertIn("can't be read", self.read(text)[1])

    def test_does_not_start_without_passwords(self):
        shutil.copyfile(serverinfo.EXAMPLE, "example.ini")
        said = io.StringIO()
        with mock.patch.multiple(serverinfo, FILE="private.ini", EXAMPLE="example.ini", problem="There is no private.ini"), \
                mock.patch("sys.stdin", None), contextlib.redirect_stdout(said), self.assertRaises(SystemExit):
            serverinfo.check()
        self.assertIn("One has been made for you", said.getvalue())
        self.assertIn("for AUTH and ADMIN", serverinfo.read("private.ini")[1])  # the example is blank

    def test_blank_password_never_works(self):
        self.assertTrue(serverinfo.AUTH and serverinfo.ADMIN)
        with mock.patch.object(cherrypy, "session", {"auth": "", "admin": ""}, create=True), mock.patch.object(server, "localInstance", False):
            self.assertEqual((server.checkAuth(False), server.checkAuth(True)), (False, False))

    def test_refused_key_is_reported_once(self):
        said = io.StringIO()
        with mock.patch("tba.requests.get", return_value=reply({"Error": "bad key"}, 401)), mock.patch.object(tba, "_refused", False), contextlib.redirect_stdout(said):
            self.assertEqual((tba.matches(EVENT), tba.rankings(EVENT)), ([], []))
        self.assertEqual(said.getvalue().count("didn't accept the TBA_KEY"), 1)

    def test_no_secrets_in_the_code(self):
        folder = os.path.dirname(serverinfo.EXAMPLE)
        for name in os.listdir(folder):
            if name.endswith(".py") or name == "private.example.ini":
                with open(os.path.join(folder, name), encoding="utf-8") as file:
                    self.assertIsNone(re.search(r"^\s*(AUTH|ADMIN|TBA_KEY|KEY)[ \t]*=[ \t]*[\"']?[\w!@#$%^&*-]{4,}[\"']?[ \t]*$", file.read(), re.M), name)
