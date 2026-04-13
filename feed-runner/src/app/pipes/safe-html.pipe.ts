import { Pipe, PipeTransform } from '@angular/core';
import { DomSanitizer, SafeHtml } from '@angular/platform-browser';

@Pipe({
    name: 'safeHtml',
    standalone: true // Must be standalone!
})
export class SafeHtmlPipe implements PipeTransform {
    constructor(private sanitizer: DomSanitizer) { }

    transform(value: string | undefined): SafeHtml {
        if (!value) return '';
        // This tells Angular to bypass its strict sanitizer and allow iframes/rich media
        return this.sanitizer.bypassSecurityTrustHtml(value);
    }
}