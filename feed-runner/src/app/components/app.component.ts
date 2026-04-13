import { Component, OnInit, ElementRef, ViewChild, AfterViewInit, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { FeedService } from '../services/feed.service';
import { FeedItem } from '../models/feed.model';
import { SafeHtmlPipe } from '../pipes/safe-html.pipe';


@Component({
  selector: 'app-root',
  standalone: true,
  imports: [CommonModule, FormsModule, SafeHtmlPipe],
  styleUrl: './app.component.scss',
  templateUrl: './app.component.html'
})
export class AppComponent implements OnInit, AfterViewInit {
  feedService = inject(FeedService);

  @ViewChild('scrollAnchor') scrollAnchor!: ElementRef;
  selectedArticle = signal<FeedItem | null>(null);

  ngOnInit() {
    this.feedService.refreshFeed();
  }

  ngAfterViewInit() {
    // INFINITE SCROLL OBSERVER
    const observer = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting && !this.feedService.isLoading()) {
        this.feedService.loadMore();
      }
    }, { rootMargin: '100px' }); // Triggers slightly before the user hits the absolute bottom

    // setTimeout ensures the view is fully rendered before trying to observe the anchor
    setTimeout(() => {
      if (this.scrollAnchor) observer.observe(this.scrollAnchor.nativeElement);
    }, 1000);
  }

  addFeed(url: string) {
    if (url) this.feedService.addSource(url);
  }

  openArticle(item: FeedItem, event: Event) {
    event.preventDefault();
    this.selectedArticle.set(item);
    document.body.style.overflow = 'hidden';
  }

  closeArticle() {
    this.selectedArticle.set(null);
    document.body.style.overflow = 'auto';
  }

  extractText(html: string): string {
    if (!html) return '';
    const doc = new DOMParser().parseFromString(html, 'text/html');
    return doc.body.textContent || '';
  }
}