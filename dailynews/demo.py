"""Offline articles installed once on the first launch."""

from .content import clean_content
from .network import Entry, Feed

DEMO_URL = "https://feedsmith.invalid/demo.xml"

ARTICLES = (
    (
        "field-notes", "A quieter way to follow the web",
        """<p>A good reading list starts with a few sources you want to return to.
        Add a publication you already read, an independent blog, or a project
        whose release notes you keep opening in a browser.</p>
        <h2>Follow a source</h2>
        <p>Open <strong>Discover &amp; Subscribe</strong> and paste a site address.
        Choose a feed from the results, look through the recent titles, and subscribe.
        Leave the filter blank to receive every entry.</p>
        <h2>Read at your own pace</h2>
        <p>Use <kbd>j</kbd> and <kbd>k</kbd> to move through the list and <kbd>Enter</kbd>
        to open your selection. Articles you open are kept in the local library,
        including images that DailyNews was able to download.</p>
        <p>The next two articles try out keyword filters and PDF archiving.
        You can remove this demo from the subscription list whenever you’re done.</p>""",
    ),
    (
        "filters", "Give a busy feed more than one place to land",
        """<p>A feed can cover several topics. Subscribe to the same feed again with
        a different keyword filter to give each topic its own article list.</p>
        <h2>Start with a phrase</h2>
        <p>Try <code>data breach</code> as a phrase or <code>flock OR privacy</code>
        to match either term. You can also separate terms with commas. DailyNews
        checks the title, the feed copy, and the extracted article text without
        requiring matching capitalization.</p>
        <h2>See the overlap</h2>
        <p>Open the parent source or the All view to read a merged list. Articles
        that match more than one subscription display their filter labels together.
        Reading or starring one copy updates that article across your library.</p>""",
    ),
    (
        "archive", "Keep a copy you can read anywhere",
        """<p>Some articles are worth keeping for reference. Click
        <strong>Save as PDF</strong> or press <kbd>p</kbd> to make a portable copy
        of the article you’re reading.</p>
        <h2>Find your archive</h2>
        <p>PDFs go into a DailyNews folder in Documents by default. You can choose
        another folder in Settings. Every PDF page carries the retrieval date and,
        when available, a link back to the original article.</p>
        <p>Use <strong>Saved</strong> to find PDFs and open them from the reader.
        Use <strong>Starred</strong> for articles you want to find again in DailyNews.
        Press <kbd>s</kbd> to star the current article.</p>""",
    ),
)


def seed(store):
    entries = tuple(Entry(key, title, "", None, clean_content(body, ""))
                    for key, title, body in ARTICLES)
    store.add_feed(Feed(DEMO_URL, "DailyNews Journal", "https://feedsmith.invalid/", "", entries), "", 0)
