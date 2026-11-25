<script>
(function () {
  try {
    var doc = (typeof window !== "undefined" && window.parent && window.parent.document) ? window.parent.document : document;

    function updateSkillPills() {
      var wraps = doc.querySelectorAll('.skills-tags-wrap');
      if (!wraps || !wraps.length) return;

      wraps.forEach(function (wrap) {
        var tags = Array.prototype.slice.call(wrap.querySelectorAll('.skill-tag:not(.skill-tag-more)'));
        var moreBadge = wrap.querySelector('.skill-tag-more');
        if (!tags.length || !moreBadge) return;

        // Reset to measure natural dimensions
        tags.forEach(function (t) { t.style.display = ''; });
        moreBadge.style.display = 'none';

        var containerWidth = wrap.clientWidth;
        if (containerWidth <= 0) return;

        var gap = 6;
        var moreWidth = 36; // approximate width of "+N" pill with padding
        var totalWidth = 0;

        // First check if all fit naturally
        for (var i = 0; i < tags.length; i++) {
          if (i > 0) totalWidth += gap;
          totalWidth += tags[i].offsetWidth;
        }

        if (totalWidth <= containerWidth) {
          return; // All fit on one line
        }

        // Need to collapse overflow
        totalWidth = 0;
        var fitsCount = 0;
        for (var j = 0; j < tags.length; j++) {
          var tagWidth = tags[j].offsetWidth;
          var neededWidth = totalWidth + (j > 0 ? gap : 0) + tagWidth + gap + moreWidth;
          if (neededWidth <= containerWidth) {
            totalWidth += (j > 0 ? gap : 0) + tagWidth;
            fitsCount++;
          } else {
            break;
          }
        }

        // Guarantee at least 1 tag is visible if container allows
        if (fitsCount === 0 && tags.length > 0) fitsCount = 1;

        var overflowCount = tags.length - fitsCount;
        if (overflowCount > 0) {
          var hiddenNames = [];
          for (var k = fitsCount; k < tags.length; k++) {
            tags[k].style.display = 'none';
            hiddenNames.push(tags[k].textContent.trim());
          }
          moreBadge.textContent = '+' + overflowCount;
          moreBadge.title = hiddenNames.join(', ');
          moreBadge.style.display = 'inline-flex';
        }
      });
    }

    // Run on initial load and subsequent frames
    updateSkillPills();
    setTimeout(updateSkillPills, 50);
    setTimeout(updateSkillPills, 250);

    // Observe size changes
    if (window.ResizeObserver && !window._skillsPillObserverAttached) {
      window._skillsPillObserverAttached = true;
      var ro = new ResizeObserver(function () {
        updateSkillPills();
      });
      var card = doc.querySelector('.sec-card');
      if (card) ro.observe(card);
      window.addEventListener('resize', updateSkillPills);
    }
  } catch (e) { /* progressive enhancement */ }
})();
</script>
