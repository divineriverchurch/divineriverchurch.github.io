import sys
with open('src/templates/index.html', 'r') as f:
    c = f.read()

old_section = '''<!-- =======================================================
      What's Happening
      ======================================================= -->
{% if home.events.published %}
<section class="section section--surface home-section">
    <div class="container">
        <div class="home-section__heading-row">
            <div class="home-section__header">
                <p class="home-section__eyebrow">{{ home.events.eyebrow }}</p>
                <h2>{{ home.events.title }}</h2>
            </div>
        </div>
        {% if home.events.action %}
        <a class="home-section__link" href="{{ home.events.action.url }}">{{ home.events.action.label }}</a>
        {% endif %}
        {% if home.events.show_published_events and events %}
        {% set featured_event = events[0] %}
        <div class="home-event-feature">
            <article
                class="home-event-card{% if not featured_event.media or not featured_event.media.poster %} home-event-card--no-media{% endif %}"
            >
                {% if featured_event.media and featured_event.media.poster %}
                <div class="home-event-card__media">
                    <img
                        class="home-event-card__image"
                        src="/{{ featured_event.media.poster }}"
                        alt="{{ featured_event.media.poster_alt or featured_event.title }}"
                        loading="lazy"
                        decoding="async"
                    ></div>
                    {% endif %}
                <div class="home-event-card__content">
                    <h3 class="home-event-card__title">{{ featured_event.title }}</h3>
                    {% if featured_event.display_date or featured_event.date %}
                    <p class="home-event-card__meta">
                        {% if featured_event.display_date or featured_event.date %}
                        <time
                            class="home-event-card__date"
                            datetime="{{ featured_event.date }}"
                        >
                            {{ featured_event.display_date or featured_event.date }}
                        </time>
                        {% endif %}
                        {% if featured_event.display_time %}
                        <span class="home-event-card__meta-separator" aria-hidden="true">
                            •
                        </span>
                        {% endif %}
                        {% if featured_event.display_time %}
                        <span class="home-event-card__time">{{ featured_event.display_time }}</span>
                        {% endif %}
                    </p>
                    {% endif %}
                    {% if featured_event.venue_short or featured_event.venue %}
                    <p class="home-event-card__venue">
                        {{ featured_event.venue_short or featured_event.venue }}
                    </p>
                    {% endif %}
                    {% if featured_event.summary %}
                    <p class="home-event-card__summary">{{ featured_event.summary }}</p>
                    {% elif featured_event.description %}
                    <p class="home-event-card__summary">{{ featured_event.description[0] }}</p>
                    {% endif %}
                    {% if featured_event.id %}
                    <div class="home-event-card__actions">
                        <a
                            class="button button--primary"
                            href="/events/#{{ featured_event.id }}"
                        >View Event Details</a>
                        {% endif %}
                    </div>
                </article>
            {% else %}
            <div class="home-empty-state">
                <p>{{ home.events.empty_message }}</p>
            </div>
            {% endif %}
        </div>
    </div>
</section>
{% endif %}'''

new_section = '''<!-- =======================================================
      What's Happening
      ======================================================= -->
{% if home.upcoming_events or home.ongoing_events %}
<section class="section section--surface home-section">
    <div class="container">
        {% if home.upcoming_events %}
        <div class="home-section__heading-row">
            <div class="home-section__header">
                <p class="home-section__eyebrow">{{ home.upcoming_events|first|default('')|e if home.upcoming_events else '' }}</p>
                <h2>Upcoming Events</h2>
            </div>
        </div>
        <div class="home-event-carousel">
            {% for event in home.upcoming_events %}
            <article class="home-event-card{% if not event.media or not event.media.poster %} home-event-card--no-media{% endif %}"
                >
                {% if event.media and event.media.poster %}
                <div class="home-event-card__media">
                    <img class="home-event-card__image"
                         src="/{{ event.media.poster }}"
                         alt="{{ event.media.poster_alt or event.title }}"
                         loading="lazy"
                         decoding="async"
                    ></div>
                    {% endif %}
                <div class="home-event-card__content">
                    <h3 class="home-event-card__title">{{ event.title }}</h3>
                    {% if event.display_date or event.date %}
                    <p class="home-event-card__meta">
                        {% if event.display_date or event.date %}
                        <time class="home-event-card__date" datetime="{{ event.date }}">
                            {{ event.display_date or event.date }}
                        </time>
                        {% endif %}
                        {% if event.start_time %}
                        <span class="home-event-card__meta-separator" aria-hidden="true">•</span>
                        <span class="home-event-card__time">{{ event.start_time }}</span>
                        {% endif %}
                    </p>
                    {% endif %}
                    {% if event.venue_short or event.venue %}
                    <p class="home-event-card__venue">{{ event.venue_short or event.venue }}</p>
                    {% endif %}
                    {% if event.summary %}
                    <p class="home-event-card__summary">{{ event.summary }}</p>
                    {% endif %}
                    <div class="home-event-card__actions">
                        <a class="button button--primary" href="/events/#{{ event.id }}">View Event Details</a>
                    </div>
                </div>
                {% endif %}
            {% endfor %}
        </div>
        {% endif %}

        {% if home.ongoing_events %}
        <div class="home-section__heading-row">
            <div class="home-section__header">
                <p class="home-section__eyebrow">{{ home.ongoing_events|first|default('')|e if home.ongoing_events else '' }}</p>
                <h2>Ongoing Events</h2>
            </div>
        </div>
        <div class="home-event-carousel">
            {% for event in home.ongoing_events %}
            <article class="home-event-card{% if not event.media or not event.media.poster %} home-event-card--no-media{% endif %}"
                >
                {% if event.media and event.media.poster %}
                <div class="home-event-card__media">
                    <img class="home-event-card__image"
                         src="/{{ event.media.poster }}"
                         alt="{{ event.media.poster_alt or event.title }}"
                         loading="lazy"
                         decoding="async"
                    ></div>
                    {% endif %}
                <div class="home-event-card__content">
                    <h3 class="home-event-card__title">{{ event.title }}</h3>
                    {% if event.display_date or event.date %}
                    <p class="home-event-card__meta">
                        {% if event.display_date or event.date %}
                        <time class="home-event-card__date" datetime="{{ event.date }}">
                            {{ event.display_date or event.date }}
                        </time>
                        {% endif %}
                        {% if event.start_time %}
                        <span class="home-event-card__meta-separator" aria-hidden="true">•</span>
                        <span class="home-event-card__time">{{ event.start_time }}</span>
                        {% endif %}
                    </p>
                    {% endif %}
                    {% if event.venue_short or event.venue %}
                    <p class="home-event-card__venue">{{ event.venue_short or event.venue }}</p>
                    {% endif %}
                    {% if event.summary %}
                    <p class="home-event-card__summary">{{ event.summary }}</p>
                    {% endif %}
                    <div class="home-event-card__actions">
                        <a class="button button--primary" href="/events/#{{ event.id }}">View Event Details</a>
                    </div>
                </div>
                {% endif %}
            {% endfor %}
        </div>
        {% endif %}

        {% if not home.upcoming_events and not home.ongoing_events %}
        <div class="home-empty-state">
            <p>{{ home.event_policy.empty_state_message }}</p>
        </div>
        {% endif %}
    </div>
</section>
{% endif %}'''

if old_section in c:
    c = c.replace(old_section, new_section)
    with open('src/templates/index.html', 'w') as f:
        f.write(c)
    print('Template updated successfully')
else:
    print('Old section not found')
    if "What's Happening" in c:
        print('Found What\'s Happening section')
    else:
        print('What\'s Happening section not found')
