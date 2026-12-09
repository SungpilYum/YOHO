async function showLatestRelease() {
  const response = await fetch('https://api.github.com/repos/SungpilYum/YOHO/releases/latest', {
    credentials: 'omit',
    referrerPolicy: 'no-referrer'
  });
  if (!response.ok) return;
  const release = await response.json();
  if (release.draft || release.prerelease || !release.tag_name || !release.published_at) return;

  const published = new Date(release.published_at);
  if (Number.isNaN(published.getTime())) return;
  const options = { timeZone: 'Asia/Seoul', year: 'numeric', month: 'long', day: 'numeric' };
  const date = document.querySelector('.release-info time');
  date.textContent = new Intl.DateTimeFormat('ko-KR', options).format(published);
  date.dateTime = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(published);
  document.querySelector('#latest-release strong').textContent = release.tag_name;

  if (release.tag_name !== document.querySelector('#installer-version').textContent) {
    document.querySelector('#new-release').hidden = false;
    document.querySelector('.actions .button').href = document.querySelector('#latest-release').href;
  }
}

// Keep the published HTML version visible if GitHub is unreachable or rate-limited.
showLatestRelease().catch(() => {});
