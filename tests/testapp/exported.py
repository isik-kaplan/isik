"""The test project's data of a person: what it exports of them, and the tables holding nothing of theirs."""

from django.db.models import Q

from isik.django.apps.exports.registry import exported
from tests.testapp.models import Parcel


exported("testapp.EmailUser", label="Your account")
exported("testapp.Widget", via="owner")
exported("testapp.Upload", secret=["api_password"])
exported("testapp.Subscription", via="holder")
# Sent or received - two keys to a person, either theirs.
exported(Parcel, rows=lambda user: Parcel.objects.filter(Q(sender=user) | Q(recipient=user)))
for label in (
    "admin.LogEntry",
    "testapp.ForceableSubscription",
    "testapp.PostCommentsCommentVotesVote",
    "testapp.PostCommentsComment",
    "testapp.PostVotesVote",
    "testapp.PostBookmarksBookmark",
    "testapp.PostNotesNote",
    "testapp.ArticleCommentsComment",
    "testapp.ThreadComment",
    "testapp.ThreadVote",
    "testapp.ThreadBookmark",
    "testapp.ThreadNote",
    "testapp.MultiVoteHostUpvotesVote",
    "testapp.MultiVoteHostHelpfulnessVote",
    "testapp.SyncTeamMembership",
    "testapp.SyncProject",
    "testapp.SyncTask",
    "testapp.SyncBoard",
    "testapp.Ticket",
    "testapp.Vault",
    "testapp.Credential",
):
    exported(label, nothing=True)
