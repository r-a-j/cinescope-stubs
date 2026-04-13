import { Injectable, signal, computed, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { FeedItem, Rss2JsonResult } from '../models/feed.model';

@Injectable({
  providedIn: 'root'
})
export class FeedService {
  private http = inject(HttpClient);

  // Point this to your local Vercel dev server for now. 
  // Update to your production Vercel URL later!
  private apiUrl = 'http://localhost:3000/api/feed?url=';

  sources = signal<string[]>([
    'https://www.slashfilm.com/feed/',
    'https://www.rogerebert.com/feed',
    'https://movieswetextedabout.com/category/movies/feed/'
  ]);

  feedItems = signal<FeedItem[]>([]);
  isLoading = signal<boolean>(false);
  activeFilter = signal<string>('All');
  sortDirection = signal<'newest' | 'oldest'>('newest');
  visibleLimit = signal<number>(12);

  availableSources = computed(() => {
    const items = this.feedItems();
    const names = items.map(item => item.sourceName).filter(Boolean) as string[];
    return ['All', ...new Set(names)];
  });

  displayedItems = computed(() => {
    let items = [...this.feedItems()];
    if (this.activeFilter() !== 'All') {
      items = items.filter(item => item.sourceName === this.activeFilter());
    }
    const direction = this.sortDirection();
    items.sort((a, b) => {
      const timeA = new Date(a.pubDate).getTime();
      const timeB = new Date(b.pubDate).getTime();
      return direction === 'newest' ? timeB - timeA : timeA - timeB;
    });
    return items.slice(0, this.visibleLimit());
  });

  async refreshFeed() {
    this.isLoading.set(true);
    let allItems: FeedItem[] = [];

    for (const source of this.sources()) {
      try {
        const url = `${this.apiUrl}${encodeURIComponent(source)}`;
        const response = await firstValueFrom(this.http.get<Rss2JsonResult>(url));

        if (response.status === 'ok') {
          // The backend already extracted the image and formatted the data!
          allItems = [...allItems, ...response.items];
        }
      } catch (error) {
        console.error(`Failed to fetch ${source} from backend`, error);
      }
    }

    this.feedItems.set(allItems);
    this.isLoading.set(false);
  }

  loadMore() {
    this.visibleLimit.update(current => current + 12);
  }

  addSource(url: string) {
    if (!this.sources().includes(url)) {
      this.sources.update(current => [...current, url]);
      this.refreshFeed();
    }
  }

  removeSource(url: string) {
    this.sources.update(current => current.filter(s => s !== url));
    this.refreshFeed();
  }
}